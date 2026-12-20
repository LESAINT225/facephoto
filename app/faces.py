"""Détection (YuNet) + empreintes faciales 128-d (SFace) avec OpenCV. ~200 Mo de RAM, CPU seulement."""
import base64
import ctypes
import io
import threading
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import config as C

Image.MAX_IMAGE_PIXELS = None  # on contrôle nous-mêmes (C.MAX_PIXELS)

_lock = threading.Lock()  # les objets OpenCV ne sont pas thread-safe
_det = _rec = None
try:
    _libc = ctypes.CDLL("libc.so.6")
except OSError:  # pas glibc (macOS...): sans effet
    _libc = None


def trim():
    """Rend à l'OS la mémoire libérée par glibc (garde la RAM stable sur une petite instance)."""
    if _libc:
        _libc.malloc_trim(0)


def _load():
    global _det, _rec
    if _det is None:
        cv2.setNumThreads(C.CV_THREADS)
        _det = cv2.FaceDetectorYN.create(
            str(C.MODELS_DIR / "face_detection_yunet_2023mar.onnx"), "", (320, 320), C.DET_SCORE, 0.3, 5000)
        _rec = cv2.FaceRecognizerSF.create(str(C.MODELS_DIR / "face_recognition_sface_2021dec.onnx"), "")


def warmup():
    with _lock:
        _load()
    trim()


def _open(src, target):
    """Ouvre une image (JPEG décodé directement à taille réduite), applique l'EXIF, renvoie (RGB, date)."""
    im = Image.open(src)
    if im.width * im.height > C.MAX_PIXELS:
        raise ValueError("image trop grande")
    taken = None
    try:
        ex = im.getexif()
        taken = ex.get_ifd(0x8769).get(0x9003) or ex.get(0x0132)
        if taken:  # "2025:06:14 15:03:22" -> "2025-06-14 15:03:22"
            taken = str(taken).strip()[:19].replace(":", "-", 2)
            if len(taken) != 19:
                taken = None
    except Exception:
        taken = None
    if im.format == "JPEG":
        im.draft("RGB", (target, target))
    im.load()
    im = ImageOps.exif_transpose(im)
    return im.convert("RGB"), taken


def _bgr(im):
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def _canvas(im):
    """Image BGR posée dans l'un des DEUX formats fixes (paysage/portrait).
    YuNet réalloue ses tampons pour chaque taille d'entrée inédite: des tailles variées feraient gonfler la RAM."""
    big = C.DETECT_MAX_SIDE
    small = big * 3 // 4
    cw, ch = (big, small) if im.width >= im.height else (small, big)
    k = min(cw / im.width, ch / im.height, 1.0)
    if k < 1.0:
        im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.BILINEAR, reducing_gap=2.0)
    bgr = _bgr(im)
    return cv2.copyMakeBorder(bgr, 0, ch - bgr.shape[0], 0, cw - bgr.shape[1], cv2.BORDER_CONSTANT, value=(114, 114, 114))


def _embed(bgr, min_px, min_score=0.0):
    """-> liste de (embedding L2-normalisé float32[128], [x, y, w, h, score])."""
    h, w = bgr.shape[:2]
    out = []
    with _lock:
        _load()
        _det.setInputSize((w, h))
        _, found = _det.detect(bgr)
        if found is None:
            return out
        for f in found:
            if f[2] < min_px or f[3] < min_px or f[14] < min_score:
                continue
            e = _rec.feature(_rec.alignCrop(bgr, f)).reshape(-1).astype(np.float32)
            n = float(np.linalg.norm(e))
            if n > 0:
                out.append((e / n, [float(v) for v in (f[0], f[1], f[2], f[3], f[14])]))
    return out


@dataclass
class Analysis:
    thumb: bytes
    tw: int
    th: int
    embs: list
    taken: str | None


def analyse(path) -> Analysis:
    """Miniature + empreintes de tous les visages d'une photo d'événement."""
    im, taken = _open(path, max(C.DETECT_MAX_SIDE, C.THUMB_SIDE))
    im.thumbnail((C.DETECT_MAX_SIDE, C.DETECT_MAX_SIDE), Image.BILINEAR, reducing_gap=2.0)
    embs = [e for e, _ in _embed(_canvas(im), C.MIN_FACE_PX)]
    im.thumbnail((C.THUMB_SIDE, C.THUMB_SIDE), Image.LANCZOS, reducing_gap=2.0)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=C.THUMB_QUALITY, optimize=True, progressive=True)
    return Analysis(buf.getvalue(), im.width, im.height, embs, taken)


class SelfieError(Exception):
    pass


def selfie_vector(data_url: str) -> np.ndarray:
    """Empreinte du plus grand visage d'un selfie reçu en data-URL. Tout reste en mémoire."""
    try:
        raw = base64.b64decode(data_url.split(",", 1)[-1], validate=False)
        if len(raw) > 4 * 1024 * 1024:
            raise SelfieError("Image trop lourde.")
        im, _ = _open(io.BytesIO(raw), 1024)
    except SelfieError:
        raise
    except Exception:
        raise SelfieError("Image illisible.")
    im.thumbnail((1024, 1024), Image.BILINEAR)
    found = _embed(_canvas(im), C.SELFIE_MIN_PX, C.SELFIE_MIN_SCORE)
    trim()
    if not found:
        raise SelfieError("Aucun visage net détecté. Rapprochez-vous, de face, bien éclairé.")
    return max(found, key=lambda t: t[1][2] * t[1][3])[0]


def query_matrix(vecs: list) -> np.ndarray:
    """Chaque selfie + leur moyenne (plus robuste aux variations d'angle)."""
    q = np.stack(vecs)
    if len(vecs) > 1:
        m = q.mean(axis=0)
        q = np.vstack([q, m / np.linalg.norm(m)])
    return q.astype(np.float32)


def match(rows, q: np.ndarray) -> set:
    """rows: [(photo_id, emb_bytes)] -> ensemble des photo_id dont un visage ressemble à la requête."""
    if not rows:
        return set()
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    mat = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), -1)
    best = (mat @ q.T).max(axis=1)
    return {int(i) for i in np.unique(ids[best >= C.MATCH_THRESHOLD])}
