"""Télécharge les deux modèles OpenCV Zoo (YuNet + SFace) avec vérification SHA-256.
Utilisé au build (Render). Ne retélécharge pas si les fichiers sont déjà là."""
import hashlib
import sys
import urllib.request
from pathlib import Path

DEST = Path(__file__).resolve().parent.parent / "models"
BASE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DEST.mkdir(exist_ok=True)
    for name, (url, digest) in MODELS.items():
        path = DEST / name
        if path.exists() and sha256(path) == digest:
            print("ok  ", name)
            continue
        print("get ", name)
        tmp = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, tmp.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        if sha256(tmp) != digest:
            tmp.unlink(missing_ok=True)
            print("SHA-256 invalide pour", name, file=sys.stderr)
            return 1
        tmp.replace(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
