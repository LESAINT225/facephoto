import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone

import anyio.to_thread
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from . import config as C
from . import faces
from .db import db, init as db_init
from .util import DUMMY_HASH, check_pw, client_ip, hash_pw, limiter, sha, zip_stream

log = logging.getLogger("facephoto")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

MIME = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
QUEUE: asyncio.Queue = None  # file des photos à analyser (un seul worker: CPU/RAM maîtrisés)

now = lambda: int(time.time())  # noqa: E731


def err(status, msg):
    raise HTTPException(status, msg)


# ------------------------------------------------------------------ chemins
def edir(eid): return C.DATA_DIR / "events" / str(eid)
def opath(eid, pid, ext): return edir(eid) / "o" / f"{pid}{ext}"
def tpath(eid, pid): return edir(eid) / "t" / f"{pid}.jpg"


# ------------------------------------------------------------------ tâches de fond
def process_photo(pid):
    with db() as c:
        r = c.execute("SELECT * FROM photos WHERE id=? AND status='pending'", (pid,)).fetchone()
    if not r:
        return
    eid = r["event_id"]
    try:
        src = opath(eid, pid, r["ext"])
        a = faces.analyse(src)
        t = tpath(eid, pid)
        t.parent.mkdir(exist_ok=True)
        t.write_bytes(a.thumb)
    except Exception as e:
        log.warning("photo %s: %s", pid, e)
        with db() as c:
            c.execute("UPDATE photos SET status='error', err=? WHERE id=?", (str(e)[:200], pid))
        return
    with db() as c:
        if not c.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():  # supprimée entre-temps
            tpath(eid, pid).unlink(missing_ok=True)
            return
        c.executemany("INSERT INTO faces(photo_id,event_id,emb) VALUES(?,?,?)",
                      [(pid, eid, e.tobytes()) for e in a.embs])
        c.execute("UPDATE photos SET status='done', tw=?, th=?, nfaces=?, taken=COALESCE(?,taken) WHERE id=?",
                  (a.tw, a.th, len(a.embs), a.taken, pid))
    del a
    faces.trim()


async def worker_loop():
    await run_in_threadpool(faces.warmup)
    while True:
        pid = await QUEUE.get()
        try:
            await run_in_threadpool(process_photo, pid)
        except Exception:
            log.exception("worker")


def purge_expired():
    """Supprime les événements expirés: photos, miniatures, empreintes faciales (fichiers + base)."""
    t = now()
    with db() as c:
        gone = [r[0] for r in c.execute("SELECT id FROM events WHERE expires<?", (t,))]
    for eid in gone:
        shutil.rmtree(edir(eid), ignore_errors=True)
        with db() as c:
            c.execute("DELETE FROM events WHERE id=?", (eid,))
        drop_results(eid)
    with db() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (t,))
        live = {r[0] for r in c.execute("SELECT id FROM events")}
    root = C.DATA_DIR / "events"
    if root.exists():  # dossiers orphelins (crash en cours de suppression)
        for d in root.iterdir():
            if d.name.isdigit() and int(d.name) not in live:
                shutil.rmtree(d, ignore_errors=True)
    if gone:
        with db() as c:
            c.execute("PRAGMA incremental_vacuum")
        log.info("purge: %d événement(s) supprimé(s)", len(gone))


async def purge_loop():
    while True:
        try:
            await run_in_threadpool(purge_expired)
        except Exception:
            log.exception("purge")
        await asyncio.sleep(C.PURGE_EVERY)


@contextlib.asynccontextmanager
async def lifespan(app):
    global QUEUE
    anyio.to_thread.current_default_thread_limiter().total_tokens = 8  # moins de threads = moins de RAM
    db_init()
    (C.DATA_DIR / "events").mkdir(parents=True, exist_ok=True)
    QUEUE = asyncio.Queue()
    with db() as c:
        for r in c.execute("SELECT id FROM photos WHERE status='pending' ORDER BY id"):
            QUEUE.put_nowait(r[0])
    tasks = [asyncio.create_task(worker_loop()), asyncio.create_task(purge_loop())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(HTTPException)
async def _http_err(request, exc):
    return JSONResponse({"error": exc.detail}, exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def _val_err(request, exc):
    return JSONResponse({"error": "Requête invalide."}, 422)


@app.middleware("http")
async def security(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and urllib.parse.urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"error": "Origine refusée."}, 403)
        limit = C.MAX_PHOTO_BYTES + 65536 if request.url.path.endswith("/photos") else 7 * 1024 * 1024
        if int(request.headers.get("content-length") or 0) > limit:
            return JSONResponse({"error": "Fichier trop volumineux."}, 413)
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["Referrer-Policy"] = "no-referrer"
    h["X-Frame-Options"] = "DENY"
    h["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    h["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                                    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    if request.url.path.startswith(("/api/", "/v/")):
        h.setdefault("Cache-Control", "no-store")
    return resp


def set_cookie(resp, request, name, value, max_age, path="/"):
    resp.set_cookie(name, value, max_age=max_age, path=path, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https")


# ------------------------------------------------------------------ pages
def page(name):
    return FileResponse(C.STATIC_DIR / name, headers={"Cache-Control": "no-cache"})


@app.get("/")
def p_index(): return page("index.html")
@app.get("/photographe")
def p_photographe(): return page("photographe.html")
@app.get("/e/{slug}")
def p_event(slug: str): return page("event.html")
@app.get("/api/config")
def config(): return {"signup_key_required": bool(C.SIGNUP_KEY)}
@app.get("/healthz")
def healthz(): return PlainTextResponse("ok")
@app.get("/robots.txt")
def robots(): return PlainTextResponse("User-agent: *\nDisallow: /\n")


# ------------------------------------------------------------------ comptes photographes
class Cred(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    key: str = Field("", max_length=200)


def user_of(request):
    tok = request.cookies.get("sid")
    if not tok:
        return None
    with db() as c:
        return c.execute("SELECT p.id, p.email FROM sessions s JOIN photographers p ON p.id=s.pid "
                         "WHERE s.token=? AND s.expires>?", (sha(tok), now())).fetchone()


def need_user(request):
    u = user_of(request)
    if not u:
        err(401, "Connexion requise.")
    return u


def start_session(resp, request, uid):
    tok = secrets.token_urlsafe(32)
    with db() as c:
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (sha(tok), uid, now() + C.SESSION_DAYS * 86400))
    set_cookie(resp, request, "sid", tok, C.SESSION_DAYS * 86400)


def auth_throttle(request):
    if not limiter.hit(("auth", client_ip(request)), C.AUTH_LIMIT, 600):
        err(429, "Trop de tentatives. Réessayez dans quelques minutes.")


@app.post("/api/p/register")
def register(body: Cred, request: Request):
    auth_throttle(request)
    if C.SIGNUP_KEY and not hmac.compare_digest(body.key.encode(), C.SIGNUP_KEY.encode()):
        err(403, "Clé d'inscription invalide.")
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        err(400, "Adresse e-mail invalide.")
    if len(body.password) < 8:
        err(400, "Mot de passe: 8 caractères minimum.")
    with db() as c:
        try:
            cur = c.execute("INSERT INTO photographers(email,pw,created) VALUES(?,?,?)",
                            (email, hash_pw(body.password), now()))
        except Exception:
            err(409, "Un compte existe déjà avec cette adresse.")
        uid = cur.lastrowid
    resp = JSONResponse({"email": email})
    start_session(resp, request, uid)
    return resp


@app.post("/api/p/login")
def login(body: Cred, request: Request):
    auth_throttle(request)
    with db() as c:
        r = c.execute("SELECT id, pw FROM photographers WHERE email=?", (body.email.strip().lower(),)).fetchone()
    ok = check_pw(body.password, r["pw"] if r else DUMMY_HASH)
    if not (r and ok):
        err(401, "E-mail ou mot de passe incorrect.")
    resp = JSONResponse({"email": body.email.strip().lower()})
    start_session(resp, request, r["id"])
    return resp


@app.post("/api/p/logout")
def logout(request: Request):
    tok = request.cookies.get("sid")
    if tok:
        with db() as c:
            c.execute("DELETE FROM sessions WHERE token=?", (sha(tok),))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("sid", path="/")
    return resp


@app.get("/api/p/me")
def me(request: Request):
    return {"email": need_user(request)["email"]}


# ------------------------------------------------------------------ événements (photographe)
class EventIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    date: str = Field(max_length=10)
    code: str = Field("", max_length=32)
    retention: int = Field(30, ge=1, le=365)


def iso_day(ts): return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def ev_json(r, **extra):
    return {"id": r["id"], "slug": r["slug"], "name": r["name"], "date": r["date"], "code": r["code"],
            "retention": r["retention"], "expires": iso_day(r["expires"]), **extra}


def stats(c, eid):
    r = c.execute("SELECT COUNT(*) total, COALESCE(SUM(status='pending'),0) pending, "
                  "COALESCE(SUM(status='done'),0) done, COALESCE(SUM(status='error'),0) error, "
                  "COALESCE(SUM(nfaces),0) faces, COALESCE(SUM(hidden),0) hidden "
                  "FROM photos WHERE event_id=?", (eid,)).fetchone()
    return dict(r)


def owned_event(c, uid, eid):
    r = c.execute("SELECT * FROM events WHERE id=? AND pid=?", (eid, uid)).fetchone()
    if not r:
        err(404, "Événement introuvable.")
    return r


@app.get("/api/p/events")
def list_events(request: Request):
    u = need_user(request)
    with db() as c:
        rows = c.execute("SELECT * FROM events WHERE pid=? ORDER BY date DESC, id DESC", (u["id"],)).fetchall()
        return [ev_json(r, stats=stats(c, r["id"])) for r in rows]


@app.post("/api/p/events")
def create_event(body: EventIn, request: Request):
    u = need_user(request)
    try:
        d = date.fromisoformat(body.date)
    except ValueError:
        err(400, "Date invalide.")
    code = body.code.strip() or "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    if len(code) < 4:
        err(400, "Le code d'accès doit faire au moins 4 caractères.")
    base = max(d, datetime.now(timezone.utc).date())  # la durée court à partir de la date (ou d'aujourd'hui)
    end = datetime.combine(base + timedelta(days=body.retention), datetime.max.time(), timezone.utc)
    with db() as c:
        cur = c.execute("INSERT INTO events(pid,slug,name,date,code,retention,created,expires) VALUES(?,?,?,?,?,?,?,?)",
                        (u["id"], secrets.token_urlsafe(6), body.name.strip(), d.isoformat(), code,
                         body.retention, now(), int(end.timestamp())))
        r = c.execute("SELECT * FROM events WHERE id=?", (cur.lastrowid,)).fetchone()
        return ev_json(r, stats=stats(c, r["id"]))


@app.get("/api/p/events/{eid}")
def get_event(eid: int, request: Request):
    u = need_user(request)
    with db() as c:
        r = owned_event(c, u["id"], eid)
        return ev_json(r, stats=stats(c, eid))


@app.delete("/api/p/events/{eid}")
def delete_event(eid: int, request: Request):
    u = need_user(request)
    with db() as c:
        owned_event(c, u["id"], eid)
        c.execute("DELETE FROM events WHERE id=?", (eid,))
    shutil.rmtree(edir(eid), ignore_errors=True)
    drop_results(eid)
    with db() as c:
        c.execute("PRAGMA incremental_vacuum")
    return {"ok": True}


# ------------------------------------------------------------------ photos (photographe)
def photo_json(r):
    return {"id": r["id"], "name": r["name"], "status": r["status"], "nfaces": r["nfaces"], "hidden": r["hidden"],
            "reports": r["reports"], "tw": r["tw"], "th": r["th"], "err": r["err"]}


@app.get("/api/p/events/{eid}/photos")
def list_photos(eid: int, request: Request, view: str = "all", offset: int = 0, limit: int = 100):
    u = need_user(request)
    hidden = 1 if view == "reported" else 0
    with db() as c:
        owned_event(c, u["id"], eid)
        rows = c.execute("SELECT * FROM photos WHERE event_id=? AND hidden=? ORDER BY taken, id LIMIT ? OFFSET ?",
                         (eid, hidden, max(1, min(limit, 1000)), max(0, offset))).fetchall()
        total = c.execute("SELECT COUNT(*) FROM photos WHERE event_id=? AND hidden=?", (eid, hidden)).fetchone()[0]
    return {"total": total, "photos": [photo_json(r) for r in rows]}


def owned_photo(c, uid, pid):
    r = c.execute("SELECT p.* FROM photos p JOIN events e ON e.id=p.event_id WHERE p.id=? AND e.pid=?",
                  (pid, uid)).fetchone()
    if not r:
        err(404, "Photo introuvable.")
    return r


@app.get("/api/p/photos/{pid}/thumb")
def p_thumb(pid: int, request: Request):
    u = need_user(request)
    with db() as c:
        r = owned_photo(c, u["id"], pid)
    f = tpath(r["event_id"], pid)
    if not f.exists():
        err(404, "Miniature indisponible.")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/p/photos/{pid}/restore")
def p_restore(pid: int, request: Request):
    u = need_user(request)
    with db() as c:
        owned_photo(c, u["id"], pid)
        c.execute("UPDATE photos SET hidden=0, reports=0 WHERE id=?", (pid,))
    return {"ok": True}


@app.delete("/api/p/photos/{pid}")
def p_delete(pid: int, request: Request):
    u = need_user(request)
    with db() as c:
        r = owned_photo(c, u["id"], pid)
        c.execute("DELETE FROM photos WHERE id=?", (pid,))  # supprime aussi les empreintes (cascade)
    opath(r["event_id"], pid, r["ext"]).unlink(missing_ok=True)
    tpath(r["event_id"], pid).unlink(missing_ok=True)
    return {"ok": True}


def sniff(head: bytes):
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"


def clean_name(raw, ext):
    n = os.path.basename(urllib.parse.unquote(raw or "").replace("\\", "/"))
    n = re.sub(r"[\x00-\x1f\x7f\"<>|:*?]", "", n).strip(" .")[:120] or "photo"
    if not n.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        n += ext
    return n


def register_photo(eid, sha_hex, name, ext, size):
    with db() as c:
        cur = c.execute("INSERT INTO photos(event_id,sha,name,ext,size,taken) VALUES(?,?,?,?,?,?) "
                        "ON CONFLICT(event_id,sha) DO NOTHING",
                        (eid, sha_hex, name, ext, size, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")))
        return cur.lastrowid if cur.rowcount else None


@app.post("/api/p/events/{eid}/photos")
async def upload(eid: int, request: Request):
    """Une photo par requête (corps brut, en streaming vers le disque). Les doublons sont ignorés (SHA-256)."""
    u = await run_in_threadpool(need_user, request)

    def check():
        with db() as c:
            r = owned_event(c, u["id"], eid)
        if r["expires"] < now():
            err(410, "Cet événement a expiré.")
        if shutil.disk_usage(C.DATA_DIR).free < C.MIN_FREE_BYTES:
            err(507, "Espace disque insuffisant.")
    await run_in_threadpool(check)

    tmpdir = edir(eid) / "tmp"
    (edir(eid) / "o").mkdir(parents=True, exist_ok=True)
    (edir(eid) / "t").mkdir(exist_ok=True)
    tmpdir.mkdir(exist_ok=True)
    tmp = tmpdir / secrets.token_hex(8)
    h, size, head = hashlib.sha256(), 0, b""
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > C.MAX_PHOTO_BYTES:
                    err(413, "Fichier trop volumineux.")
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                h.update(chunk)
                f.write(chunk)
        ext = sniff(head)
        if not ext:
            err(415, "Format non pris en charge (JPEG, PNG ou WebP).")
        name = clean_name(request.headers.get("x-filename"), ext)
        pid = await run_in_threadpool(register_photo, eid, h.hexdigest(), name, ext, size)
        if pid is None:
            return {"status": "duplicate"}
        try:
            os.replace(tmp, opath(eid, pid, ext))
        except OSError:
            with db() as c:
                c.execute("DELETE FROM photos WHERE id=?", (pid,))
            err(500, "Écriture impossible.")
        QUEUE.put_nowait(pid)
        return {"status": "ok", "id": pid}
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ participant
RESULTS: dict = {}  # recherches en cours: uniquement en mémoire, jamais écrites sur disque
RES_LOCK = threading.Lock()


def drop_results(eid):
    with RES_LOCK:
        for k in [k for k, v in RESULTS.items() if v["eid"] == eid]:
            del RESULTS[k]


def put_result(eid, slug, ids):
    tok = secrets.token_urlsafe(24)
    t = time.time()
    with RES_LOCK:
        for k in [k for k, v in RESULTS.items() if v["exp"] < t]:
            del RESULTS[k]
        if len(RESULTS) > 5000:
            del RESULTS[min(RESULTS, key=lambda k: RESULTS[k]["exp"])]
        RESULTS[tok] = {"eid": eid, "slug": slug, "ids": set(ids), "exp": t + C.RESULT_TTL}
    return tok


def get_result(request):
    r = RESULTS.get(request.cookies.get("pv", ""))
    if not r or r["exp"] < time.time():
        err(401, "Session expirée. Relancez la recherche.")
    return r


def live_event(slug):
    with db() as c:
        r = c.execute("SELECT * FROM events WHERE slug=? AND expires>?", (slug, now())).fetchone()
    if not r:
        err(404, "Événement introuvable ou expiré.")
    return r


def verify_code(request, ev, code):
    key = ("code", client_ip(request))
    if limiter.blocked(key, C.CODE_FAIL_LIMIT, C.SEARCH_WINDOW):
        err(429, "Trop d'essais. Réessayez dans quelques minutes.")
    if not hmac.compare_digest(code.strip().upper().encode(), ev["code"].strip().upper().encode()):
        limiter.add(key)
        err(403, "Code d'accès incorrect.")


@app.get("/api/e/{slug}")
def event_info(slug: str):
    r = live_event(slug)
    return {"name": r["name"], "date": r["date"], "expires": iso_day(r["expires"])}


class CodeIn(BaseModel):
    code: str = Field(max_length=64)


@app.post("/api/e/{slug}/check")
def event_check(slug: str, body: CodeIn, request: Request):
    verify_code(request, live_event(slug), body.code)
    return {"ok": True}


class SearchIn(BaseModel):
    code: str = Field(max_length=64)
    consent: bool = False
    selfies: list[str] = Field(min_length=1, max_length=3)


def do_search(slug, body: SearchIn, request):
    ev = live_event(slug)
    verify_code(request, ev, body.code)
    if not body.consent:
        err(400, "Le consentement est requis pour lancer la recherche.")
    vecs, problems = [], []
    for i, s in enumerate(body.selfies, 1):
        try:
            vecs.append(faces.selfie_vector(s))
        except faces.SelfieError as e:
            problems.append(f"Selfie {i}: {e}")
    if not vecs:
        err(422, problems[0] if len(problems) == 1 else " ".join(problems))
    q = faces.query_matrix(vecs)
    del body, vecs  # les selfies ne sont plus référencés
    with db() as c:
        rows = c.execute("SELECT f.photo_id, f.emb FROM faces f JOIN photos p ON p.id=f.photo_id "
                         "WHERE f.event_id=? AND p.hidden=0 AND p.status='done'", (ev["id"],)).fetchall()
    ids = faces.match(rows, q)
    return ev, ids, problems


def visible_photos(res):
    ids = list(res["ids"])
    if not ids:
        return []
    with db() as c:
        return c.execute(
            f"SELECT p.* FROM photos p JOIN events e ON e.id=p.event_id WHERE p.event_id=? AND p.hidden=0 "
            f"AND p.status='done' AND e.expires>? AND p.id IN ({','.join('?' * len(ids))}) ORDER BY p.taken, p.id",
            (res["eid"], now(), *ids)).fetchall()


def listing(res):
    rows = visible_photos(res)
    res["ids"] = {r["id"] for r in rows}
    return [{"id": r["id"], "name": r["name"], "tw": r["tw"], "th": r["th"]} for r in rows]


@app.post("/api/e/{slug}/search")
async def search(slug: str, request: Request):
    ip = client_ip(request)
    if not limiter.hit(("search", ip), C.SEARCH_LIMIT, C.SEARCH_WINDOW):
        raise HTTPException(429, "Limite atteinte: 20 recherches toutes les 10 minutes. Réessayez plus tard.",
                            headers={"Retry-After": str(C.SEARCH_WINDOW)})
    raw, n = [], 0
    async for chunk in request.stream():  # corps lu en mémoire, borné; rien n'est écrit sur disque
        n += len(chunk)
        if n > 6 * 1024 * 1024:
            err(413, "Selfies trop volumineux.")
        raw.append(chunk)
    try:
        body = SearchIn.model_validate_json(b"".join(raw))
    except ValidationError:
        err(422, "Requête invalide.")
    del raw
    ev, ids, problems = await run_in_threadpool(do_search, slug, body, request)
    tok = put_result(ev["id"], slug, ids)
    res = RESULTS[tok]
    out = {"event": {"name": ev["name"], "date": ev["date"]}, "photos": await run_in_threadpool(listing, res),
           "warnings": problems}
    resp = JSONResponse(out)
    set_cookie(resp, request, "pv", tok, C.RESULT_TTL, path="/v")
    return resp


@app.get("/v/list")
def v_list(request: Request):
    res = get_result(request)
    with db() as c:
        ev = c.execute("SELECT name,date FROM events WHERE id=? AND expires>?", (res["eid"], now())).fetchone()
    if not ev:
        err(404, "Événement introuvable ou expiré.")
    return {"slug": res["slug"], "event": {"name": ev["name"], "date": ev["date"]}, "photos": listing(res)}


def view_photo(request, pid):
    res = get_result(request)
    if pid not in res["ids"]:
        err(404, "Photo introuvable.")
    with db() as c:
        r = c.execute("SELECT p.* FROM photos p JOIN events e ON e.id=p.event_id WHERE p.id=? AND p.event_id=? "
                      "AND p.hidden=0 AND p.status='done' AND e.expires>?", (pid, res["eid"], now())).fetchone()
    if not r:
        err(404, "Photo introuvable.")
    return res, r


@app.get("/v/thumb/{pid}")
def v_thumb(pid: int, request: Request):
    _, r = view_photo(request, pid)
    return FileResponse(tpath(r["event_id"], pid), media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/v/full/{pid}")
def v_full(pid: int, request: Request):
    _, r = view_photo(request, pid)
    return FileResponse(opath(r["event_id"], pid, r["ext"]), media_type=MIME[r["ext"]], filename=r["name"],
                        content_disposition_type="attachment", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/v/zip")
def v_zip(request: Request):
    res = get_result(request)
    rows = visible_photos(res)
    if not rows:
        err(404, "Aucune photo à télécharger.")
    used, files = set(), []
    for r in rows:
        base, dot, suffix = r["name"].rpartition(".")
        name, k = r["name"], 1
        while name.lower() in used:
            k += 1
            name = f"{base} ({k}).{suffix}" if dot else f"{name} ({k})"
        used.add(name.lower())
        files.append((name, opath(r["event_id"], r["id"], r["ext"])))
    return StreamingResponse(zip_stream(files), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="photos-{res["slug"]}.zip"'})


@app.post("/v/report/{pid}")
def v_report(pid: int, request: Request):
    res, r = view_photo(request, pid)
    if not limiter.hit(("report", client_ip(request)), 30, 600):
        err(429, "Trop de signalements. Réessayez plus tard.")
    with db() as c:  # la photo disparaît immédiatement de toutes les recherches
        c.execute("UPDATE photos SET hidden=1, reports=reports+1 WHERE id=?", (pid,))
    res["ids"].discard(pid)
    return {"ok": True}


@app.post("/v/clear")
def v_clear(request: Request):
    with RES_LOCK:
        RESULTS.pop(request.cookies.get("pv", ""), None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("pv", path="/v")
    return resp


app.mount("/static", StaticFiles(directory=C.STATIC_DIR), name="static")
