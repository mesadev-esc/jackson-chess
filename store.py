"""Where the accounts document lives, so a new update never loses player data.

Two places can hold the document:

* a JSON file (the default), next to server.py or at ACCOUNTS_PATH;
* MongoDB Atlas, when MONGODB_URI is set. Atlas is not part of the server disk,
  so the data stays when Render builds a new version of the site.

The JSON file is always written. The database is written after it, so a
database outage cannot lose a game result. `status()` says which place really
holds the data; /health prints it.
"""
import json
import os
import threading
import time
from pathlib import Path

FILE = Path(os.environ.get("ACCOUNTS_PATH") or Path(__file__).with_name("accounts.json"))
URI = os.environ.get("MONGODB_URI", "").strip()
DB = os.environ.get("MONGODB_DB", "jackson_chess")
KEY = "accounts"
DEFAULT = {"users": {}, "sessions": {}, "challenges": {}}

lock = threading.Lock()
_database = None
_connect_error = ""       # why the database is not in use, if it is not
_remote_users = None      # users in the database at the last good read or write
_last_save = ""
_last_error = ""


def backend():
    """Say where the data is kept. Shown at startup."""
    if URI:
        return "MongoDB Atlas (" + DB + ") and " + str(FILE)
    return "JSON file " + str(FILE)


def status():
    """What is really in use now, for /health and the log."""
    if not URI:
        return {"store": "JSON file", "atlas": "off",
                "detail": "MONGODB_URI is not set"}
    if _database is None:
        return {"store": "JSON file", "atlas": "error",
                "detail": _connect_error or "not connected"}
    return {"store": "MongoDB Atlas", "atlas": "on", "database": DB,
            "users_in_database": _remote_users, "last_save": _last_save,
            "detail": _last_error}


def _db():
    """Open the Atlas collection once. Returns None when Atlas is not in use."""
    global _database, _connect_error
    if not URI:
        return None
    if _database is None:
        try:
            import pymongo
            client = pymongo.MongoClient(URI, serverSelectionTimeoutMS=5000,
                                         connectTimeoutMS=5000)
            client.admin.command("ping")   # a real connection, so errors show at once
            _database = client[DB]["state"]
            _connect_error = ""
        except Exception as e:  # pymongo missing, no dnspython, bad URI, no network
            _connect_error = str(e)
            print("MongoDB is not available, the JSON file is used:", e)
            return None
    return _database


def _from_file():
    try:
        doc = json.loads(FILE.read_text())
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def load():
    """Read the whole document. Atlas wins when it answers; the file is the fallback."""
    global _remote_users, _last_error
    doc = None
    db = _db()
    if db is not None:
        try:
            found = db.find_one({"_id": KEY}, {"data": 1})
            doc = found.get("data") if found else None
            _remote_users = len((doc or {}).get("users") or {})
        except Exception as e:
            _last_error = str(e)
            print("Could not read the database:", e)
    if doc is None:
        doc = _from_file()
    elif not (doc.get("users") or {}):
        # The database is empty. Players made while it was off live in the file;
        # keep them, and the next save copies them up.
        local = _from_file()
        if local and local.get("users"):
            print("The database has no players; keeping the players in the JSON file.")
            doc = local
    return doc if isinstance(doc, dict) else dict(DEFAULT)


def save(doc):
    """Write the whole document. The file write is atomic; the database is best effort."""
    global _remote_users, _last_save, _last_error
    with lock:
        try:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, indent=1))
            with open(tmp, "rb") as handle:
                os.fsync(handle.fileno())
            os.replace(tmp, FILE)
        except OSError as e:
            print("Could not save accounts:", e)
        db = _db()
        if db is None:
            return
        count = len(doc.get("users") or {})
        if count == 0 and _remote_users != 0:
            # The database may hold players we could not read. Do not erase them.
            _last_error = "the document has no users, so the database was left alone"
            print("Not saving to MongoDB:", _last_error)
            return
        try:
            db.update_one({"_id": KEY}, {"$set": {"data": doc}}, upsert=True)
            _remote_users = count
            _last_save = time.strftime("%Y-%m-%d %H:%M:%S")
            _last_error = ""
        except Exception as e:
            _last_error = str(e)
            print("Could not save to the database:", e)
