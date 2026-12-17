"""Live book detection on a camera feed. Press S to save one crop per book, Q to quit.

Made for ordinary laptops (no graphics card):
    --every 3     run the detector on every 3rd frame and keep drawing the last boxes in between
    --imgsz 480   a smaller detector input is faster; 640 is a little more accurate
The newest detector in weights/ is used unless --weights is given.

    python vision/live_book_detector.py --camera 1
    python vision/live_book_detector.py --camera 1 --backend msmf
    python vision/live_book_detector.py --camera 1 --every 4 --imgsz 416     # slower laptops
"""
import argparse
import sys
import tempfile
import time
from pathlib import Path

import cv2

VISION_DIR = Path(__file__).resolve().parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))


def newest_weights(repo_root):
    for name in ("book_detector_v6_best.pt", "book_detector_v5_best.pt", "book_detector_v4_best.pt",
                 "book_detector_v3_best.pt", "book_detector_v2_best.pt"):
        if (repo_root / "weights" / name).is_file():
            return repo_root / "weights" / name
    return None


def open_camera(source, backend="auto"):
    """Open a camera index or stream URL, falling back across Windows backends (DSHOW -> MSMF -> default)."""
    if isinstance(source, str) and not source.isdigit():
        cap = cv2.VideoCapture(source)
        if cap.isOpened():
            return cap, "stream"
        cap.release()
        return None, None

    index = int(source)
    backend_map = {
        "dshow": [("DSHOW", cv2.CAP_DSHOW)],
        "msmf": [("MSMF", cv2.CAP_MSMF)],
        "default": [("DEFAULT", cv2.CAP_ANY)],
        "auto": [("DSHOW", cv2.CAP_DSHOW), ("MSMF", cv2.CAP_MSMF), ("DEFAULT", cv2.CAP_ANY)],
    }
    for name, api in backend_map[backend]:
        cap = cv2.VideoCapture(index, api)
        if cap.isOpened():
            ok, _ = cap.read()
            if ok:
                return cap, name
        cap.release()
    return None, None


def main():
    repo_root = VISION_DIR.parent
    parser = argparse.ArgumentParser(description="Run book detection on a live camera.")
    parser.add_argument("--camera", default="1", help="Camera index (e.g. 0, 1, 2) or stream URL (default 1)")
    parser.add_argument("--backend", choices=("auto", "dshow", "msmf", "default"), default="auto",
                        help="Video capture backend (default auto: tries DSHOW then MSMF)")
    parser.add_argument("--preview", action="store_true", help="Show the camera feed only.")
    parser.add_argument("--weights", type=Path, default=None, help="Default: newest detector in weights/")
    parser.add_argument("--every", type=int, default=3, help="Detect on every Nth frame (default 3)")
    parser.add_argument("--imgsz", type=int, default=480, help="Detector input size (default 480)")
    parser.add_argument("--conf", type=float, default=0.35, help="Box confidence (default 0.35)")
    args = parser.parse_args()

    model = None
    if not args.preview:
        weights = args.weights or newest_weights(repo_root)
        if weights is None or not Path(weights).is_file():
            parser.error("No detector weights found. Put book_detector_v6_best.pt (or v2) in weights/.")
        from ultralytics import YOLO

        model = YOLO(str(weights))
        print(f"Using {Path(weights).name}, detecting every {args.every} frame(s) at {args.imgsz} px")

    camera, used_backend = open_camera(args.camera, args.backend)
    if camera is None:
        raise SystemExit(
            f"Could not open camera {args.camera} (backend={args.backend}). "
            "Check DroidCam or OBS Virtual Camera."
        )
    print(f"Opened camera {args.camera} via {used_backend}")

    result, frame_number, shown, started = None, 0, 0, time.monotonic()
    try:
        while True:
            ok, frame = camera.read()
            if not ok:
                raise SystemExit(f"Camera {args.camera} opened but returned no frame.")
            frame_number += 1

            view = frame
            if model is not None:
                if result is None or frame_number % max(1, args.every) == 0:
                    result = model.predict(frame, conf=args.conf, imgsz=args.imgsz, verbose=False)[0]
                view = frame.copy()
                for x1, y1, x2, y2 in result.boxes.xyxy.int().cpu().tolist():
                    cv2.rectangle(view, (x1, y1), (x2, y2), (0, 200, 0), 2)
                cv2.putText(view, f"{len(result.boxes)} book(s)", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                            (0, 200, 0), 2)

            shown += 1
            fps = shown / max(1e-6, time.monotonic() - started)
            cv2.putText(view, f"{fps:.0f} fps", (10, view.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                        (255, 255, 255), 2)
            cv2.imshow("Library camera - S to save books, Q to quit", view)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("s") and model is not None:
                result = model.predict(frame, conf=args.conf, imgsz=args.imgsz, verbose=False)[0]  # fresh
                if len(result.boxes) == 0:
                    print("No books detected. Try again with the covers visible.")
                    continue
                crop_dir = Path(tempfile.mkdtemp(prefix="book-crops-"))
                for index, (x1, y1, x2, y2) in enumerate(result.boxes.xyxy.int().cpu().tolist(), start=1):
                    crop = frame[y1:y2, x1:x2]
                    if crop.size == 0:
                        continue
                    crop_path = crop_dir / f"book_{index}.png"
                    if cv2.imwrite(str(crop_path), crop):
                        print(f"Saved {crop_path}")
                print(f"Crops folder: {crop_dir}")
    finally:
        camera.release()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass


if __name__ == "__main__":
    main()
