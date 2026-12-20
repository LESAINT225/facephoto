"""Configuration (tout est surchargeable par variables d'environnement)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _i(name, default):
    return int(os.environ.get(name, default))


def _f(name, default):
    return float(os.environ.get(name, default))


DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("MODELS_DIR", ROOT / "models"))
STATIC_DIR = ROOT / "static"
DB_PATH = DATA_DIR / "app.db"

# Sur Render, Cloudflare est devant l'app: on peut faire confiance à CF-Connecting-IP.
TRUST_PROXY = os.environ.get("TRUST_PROXY", "1" if os.environ.get("RENDER") else "0") == "1"

# Inscription photographes: si SIGNUP_KEY est défini, il faut le fournir pour créer un compte.
SIGNUP_KEY = os.environ.get("SIGNUP_KEY", "")

# Photos
MAX_PHOTO_BYTES = _i("MAX_PHOTO_MB", 40) * 1024 * 1024
MAX_PIXELS = _i("MAX_MEGAPIXELS", 120) * 1_000_000
MIN_FREE_BYTES = _i("MIN_FREE_MB", 200) * 1024 * 1024
THUMB_SIDE = _i("THUMB_SIDE", 720)
THUMB_QUALITY = _i("THUMB_QUALITY", 76)

# Visages
CV_THREADS = _i("CV_THREADS", 1)
DETECT_MAX_SIDE = _i("DETECT_MAX_SIDE", 1600)  # côté max de l'image analysée
DET_SCORE = _f("DET_SCORE", 0.75)  # seuil de détection (photos d'événement)
MIN_FACE_PX = _i("MIN_FACE_PX", 32)  # visage minimal pris en compte (px, image analysée)
SELFIE_MIN_SCORE = _f("SELFIE_MIN_SCORE", 0.85)
SELFIE_MIN_PX = _i("SELFIE_MIN_PX", 64)
MATCH_THRESHOLD = _f("MATCH_THRESHOLD", 0.38)  # cosinus SFace (0.363 = valeur OpenCV)

# Limites de débit (par adresse IP)
SEARCH_LIMIT = _i("SEARCH_LIMIT", 20)
SEARCH_WINDOW = _i("SEARCH_WINDOW", 600)
CODE_FAIL_LIMIT = _i("CODE_FAIL_LIMIT", 10)
AUTH_LIMIT = _i("AUTH_LIMIT", 15)

# Durées
SESSION_DAYS = _i("SESSION_DAYS", 14)
RESULT_TTL = _i("RESULT_TTL", 2 * 3600)  # durée de validité d'une recherche (secondes)
PURGE_EVERY = _i("PURGE_EVERY", 900)
