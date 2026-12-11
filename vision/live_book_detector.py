import argparse
import tempfile
from pathlib import Path

import cv2


def main():
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Run book detection on a live camera.")
    parser.add_argument("--camera", type=int, default=1)
    parser.add_argument("--preview", action="store_true", help="Show the camera feed only.")
    parser.add_argument(
        "--weights",
        type=Path,
        default=repo_root / "weights" / "book_detector_v2_best.pt",
    )
    args = parser.parse_args()

    model = None
    if not args.preview:
        if not args.weights.is_file():
            parser.error(f"Weights file not found: {args.weights}")

        from ultralytics import YOLO

        model = YOLO(str(args.weights))

    camera = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW)
    try:
        if not camera.isOpened():
            raise SystemExit(f"Could not open camera {args.camera}. Check OBS Virtual Camera.")

        while True:
            ok, frame = camera.read()
            if not ok:
                raise SystemExit(f"Camera {args.camera} opened but returned no frame.")

            if model is not None:
                result = model.predict(frame, conf=0.25, imgsz=640, verbose=False)[0]
                frame = result.plot()

            cv2.imshow("Library camera - Q to quit", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("s") and model is not None:
                if len(result.boxes) == 0:
                    print("No books detected. Try again with the covers visible.")
                    continue

                crop_dir = Path(tempfile.mkdtemp(prefix="book-crops-"))
                coordinates = result.boxes.xyxy.int().cpu().tolist()

                for index, (x1, y1, x2, y2) in enumerate(coordinates, start=1):
                    crop = result.orig_img[y1:y2, x1:x2]
                    if crop.size == 0:
                        continue
                    crop_path = crop_dir / f"book_{index}.png"
                    if cv2.imwrite(str(crop_path), crop):
                        print(f"Saved {crop_path}")
                    else:
                        print(f"Could not save {crop_path}")
    finally:
        camera.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()