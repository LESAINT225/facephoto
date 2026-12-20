import hashlib
import hmac
import ipaddress
import os
import threading
import time
import zipfile
from collections import deque

from . import config as C


# ---------- mots de passe (scrypt, stdlib) ----------
def hash_pw(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"s1${salt.hex()}${dk.hex()}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        new = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(new.hex(), dk)
    except Exception:
        return False


DUMMY_HASH = hash_pw("dummy-password-for-timing")


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- IP & limitation de débit ----------
def client_ip(request) -> str:
    ip = request.client.host if request.client else "?"
    if C.TRUST_PROXY:
        h = request.headers
        ip = (h.get("cf-connecting-ip") or h.get("true-client-ip")
              or (h.get("x-forwarded-for") or "").split(",")[0].strip() or ip)
    try:
        a = ipaddress.ip_address(ip)
        if a.version == 6:  # un abonné IPv6 dispose d'un /64
            return str(ipaddress.ip_network(f"{a}/64", strict=False))
    except ValueError:
        pass
    return ip


class Limiter:
    """Fenêtre glissante en mémoire (le service tourne en un seul process)."""

    def __init__(self):
        self.h: dict = {}
        self.lock = threading.Lock()
        self.gc_at = 0.0

    def _q(self, key, window, now):
        q = self.h.setdefault(key, deque())
        while q and q[0] <= now - window:
            q.popleft()
        return q

    def hit(self, key, limit, window) -> bool:
        """Enregistre une tentative; False si la limite est atteinte."""
        now = time.monotonic()
        with self.lock:
            q = self._q(key, window, now)
            if len(q) >= limit:
                return False
            q.append(now)
            if now > self.gc_at:
                self.gc_at = now + 300
                for k in [k for k, v in self.h.items() if not v or v[-1] < now - 3600]:
                    del self.h[k]
            return True

    def blocked(self, key, limit, window) -> bool:
        with self.lock:
            return len(self._q(key, window, time.monotonic())) >= limit

    def add(self, key):
        with self.lock:
            self.h.setdefault(key, deque()).append(time.monotonic())


limiter = Limiter()


# ---------- ZIP en streaming (sans fichier temporaire, mémoire constante) ----------
class _Sink:
    def __init__(self):
        self.buf = []

    def write(self, b):
        self.buf.append(bytes(b))
        return len(b)

    def flush(self):
        pass

    def take(self):
        d = b"".join(self.buf)
        self.buf.clear()
        return d


def zip_stream(files):
    """files: itérable de (nom_dans_zip, chemin). Génère les octets du ZIP au fil de l'eau."""
    sink = _Sink()
    zf = zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True)  # JPEG: inutile de recompresser
    for arc, path in files:
        try:
            size = os.path.getsize(path)
            f = open(path, "rb")
        except OSError:
            continue
        zi = zipfile.ZipInfo(arc, time.localtime(os.path.getmtime(path))[:6])
        zi.compress_type = zipfile.ZIP_STORED
        zi.file_size = size
        with f, zf.open(zi, "w", force_zip64=size > 0xFFFF0000) as out:
            while chunk := f.read(1 << 20):
                out.write(chunk)
                yield sink.take()
        yield sink.take()
    zf.close()
    yield sink.take()
