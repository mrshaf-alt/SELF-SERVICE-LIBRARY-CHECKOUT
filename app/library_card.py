"""Library cards: draw a printable card with the student's QR code, and read the QR code back
from a camera photo at the kiosk.

The QR holds "LIBCARD1:" plus the user's secret card token (users.qr_token). Only the token
identifies the student, so a lost card is cancelled by issuing a new token (staff Library Cards tab).
"""
import io

import qrcode
import zxingcpp
from PIL import Image, ImageDraw, ImageFont, ImageOps

PREFIX = "LIBCARD1:"
CARD_SIZE = (1012, 638)            # standard bank-card shape (85.6 x 54 mm) at 300 dpi
NAVY, INK, SOFT, PAPER, GOLD = (23, 37, 84), (20, 33, 61), (74, 85, 104), (251, 250, 247), (242, 193, 78)


def card_payload(qr_token):
    return PREFIX + qr_token


def _font(size, bold=False):
    """A clear font on Windows, macOS or Linux; Pillow's own font if none is found."""
    names = (["arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"] if bold
             else ["arial.ttf", "Arial.ttf", "DejaVuSans.ttf"])
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _fit(draw, text, font_size, max_width, bold=False):
    """Shrink long text (e.g. a long name) until it fits."""
    size = font_size
    while size > 18:
        font = _font(size, bold)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 2
    return _font(size, bold)


def make_card(full_name, user_code, qr_token, photo_path=None):
    """Return the card as PNG bytes, ready to download and print."""
    card = Image.new("RGB", CARD_SIZE, PAPER)
    draw = ImageDraw.Draw(card)
    width, height = CARD_SIZE

    draw.rectangle((0, 0, width, 120), fill=NAVY)
    draw.text((40, 30), "LIBRARY CARD", font=_font(40, bold=True), fill=(255, 255, 255))
    draw.text((40, 80), "Self-service checkout", font=_font(24), fill=GOLD)

    # passport photo (or a plain placeholder)
    photo_box = (40, 150, 260, 414)
    if photo_path:
        photo = ImageOps.fit(Image.open(photo_path).convert("RGB"),
                            (photo_box[2] - photo_box[0], photo_box[3] - photo_box[1]))
        card.paste(photo, photo_box[:2])
    else:
        draw.rectangle(photo_box, fill=(225, 225, 230))
        draw.text((80, 270), "No photo", font=_font(24), fill=SOFT)
    draw.rectangle(photo_box, outline=(200, 200, 205), width=2)

    # QR code, large with a white quiet zone so cameras read it easily
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(card_payload(qr_token))
    qr.make(fit=True)
    qr_image = qr.make_image(fill_color="black", back_color="white").get_image().convert("RGB").resize((330, 330))
    card.paste(qr_image, (width - 370, 150))

    text_x, text_width = 290, width - 370 - 290 - 20
    draw.text((text_x, 160), "Name", font=_font(22), fill=SOFT)
    draw.text((text_x, 188), full_name, font=_fit(draw, full_name, 36, text_width, bold=True), fill=INK)
    draw.text((text_x, 260), "Library ID", font=_font(22), fill=SOFT)
    draw.text((text_x, 288), user_code, font=_font(36, bold=True), fill=INK)

    draw.rectangle((0, height - 90, width, height), fill=(236, 233, 225))
    draw.text((40, height - 64), "Scan the QR code at the checkout kiosk. If found, return to the library.",
              font=_fit(draw, "Scan the QR code at the checkout kiosk. If found, return to the library.", 24,
                        width - 80), fill=SOFT)

    buffer = io.BytesIO()
    card.save(buffer, "PNG", dpi=(300, 300))
    return buffer.getvalue()


def read_card(image):
    """Find a library-card QR code in a photo (PIL image or image bytes).
    Returns the card token, or None if no library-card QR is found."""
    if isinstance(image, (bytes, bytearray)):
        image = Image.open(io.BytesIO(image))
    image = ImageOps.exif_transpose(image).convert("RGB")
    # try the photo as it is, then a greyscale, higher-contrast copy (dim kiosk lighting)
    for view in (image, ImageOps.autocontrast(image.convert("L"))):
        for result in zxingcpp.read_barcodes(view):
            if result.text.startswith(PREFIX) and len(result.text) > len(PREFIX):
                return result.text[len(PREFIX):]
    return None
