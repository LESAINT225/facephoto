import contextlib
import sqlite3

from .config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS photographers(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, pid INTEGER NOT NULL REFERENCES photographers(id) ON DELETE CASCADE,
  expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, pid INTEGER NOT NULL REFERENCES photographers(id) ON DELETE CASCADE,
  slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, date TEXT NOT NULL, code TEXT NOT NULL,
  retention INTEGER NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  sha TEXT NOT NULL, name TEXT NOT NULL, ext TEXT NOT NULL, size INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', err TEXT, tw INTEGER, th INTEGER,
  nfaces INTEGER NOT NULL DEFAULT 0, taken TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0, reports INTEGER NOT NULL DEFAULT 0,
  UNIQUE(event_id, sha));
CREATE INDEX IF NOT EXISTS photos_event ON photos(event_id, hidden, status);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY, photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
  event_id INTEGER NOT NULL, emb BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS faces_event ON faces(event_id);
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
"""


def init():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    new = not DB_PATH.exists()
    c = sqlite3.connect(DB_PATH)
    if new:
        c.execute("PRAGMA auto_vacuum=INCREMENTAL")  # doit précéder la création des tables
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    c.commit()
    c.close()


@contextlib.contextmanager
def db():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA secure_delete=ON")  # les pages libérées sont écrasées (empreintes comprises)
    try:
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally:
        c.close()
