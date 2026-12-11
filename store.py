"""Where the accounts document lives, so a new update never loses player data.

Two places can hold the document:

* a JSON file (the default), next to server.py or at ACCOUNTS_PATH;
* MongoDB Atlas, when MONGODB_URI is set. Atlas is not part of the server disk,
  so the data stays when Render builds a new version of the site.

The JSON file is always written. The database is written after it, so a
database outage cannot lose a game result.
"""
import json
import os
import threading
from pathlib import Path

FILE = Path(os.environ.get("ACCOUNTS_PATH") or Path(__file__).with_name("accounts.json"))
URI = os.environ.get("MONGODB_URI", "").strip()
DB = os.environ.get("MONGODB_DB", "jackson_chess")
KEY = "accounts"
DEFAULT = {"users": {}, "sessions": {}, "challenges": {}}

lock = threading.Lock()
_database = None
_writes_ok = False


def backend():
    """Say where the data is kept. Shown at startup."""
    if URI:
        return "MongoDB Atlas (" + DB + ") and " + str(FILE)
    return "JSON file " + str(FILE)


def _db():
    """Open the Atlas collection once. Returns None when Atlas is not in use."""
    global _database
    if not URI:
        return None
    if _database is None:
        try:
            import pymongo
            _database = pymongo.MongoClient(URI, serverSelectionTimeoutMS=4000,
                                            connectTimeoutMS=4000)[DB]["state"]
        except Exception as e:  # pymongo missing, or a bad connection string
            print("MongoDB is not available, the JSON file is used:", e)
            return None
    return _database


def load():
    """Read the whole document. Atlas wins when it answers; the file is the fallback."""
    global _writes_ok
    doc = None
    db = _db()
    if db is not None:
        try:
            found = db.find_one({"_id": KEY}, {"data": 1})
            doc = found.get("data") if found else None
            _writes_ok = True
        except Exception as e:
            print("Could not read the database:", e)
    if doc is None:
        try:
            doc = json.loads(FILE.read_text())
        except (OSError, ValueError):
            doc = None
    return doc if isinstance(doc, dict) else dict(DEFAULT)


def save(doc):
    """Write the whole document. The file write is atomic; the database is best effort."""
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
        if db is not None and _writes_ok:
            try:
                db.update_one({"_id": KEY}, {"$set": {"data": doc}}, upsert=True)
            except Exception as e:
                print("Could not save to the database:", e)
