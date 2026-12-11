"""Accounts: usernames, passwords, sessions, Elo ratings and the leaderboard.

Passwords are stored as salted PBKDF2-SHA256 hashes. Everything lives in one
JSON file so it survives a server restart. Set ACCOUNTS_PATH to move that file.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

START_ELO = 350
FLOOR_ELO = 100
K_FACTOR = 20          # chess.com moves an established rating by about this much
STORE = Path(os.environ.get("ACCOUNTS_PATH") or Path(__file__).with_name("accounts.json"))

lock = threading.RLock()
users = {}             # lower-case username -> record
sessions = {}          # token -> lower-case username
loaded = False


def _load():
    global loaded
    if loaded:
        return
    loaded = True
    try:
        data = json.loads(STORE.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    for key, rec in (data.get("users") or {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("hash"), str):
            users[key] = rec
    for token, key in (data.get("sessions") or {}).items():
        if key in users:
            sessions[token] = key


def _save():
    tmp = STORE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"users": users, "sessions": sessions}, indent=1))
        os.replace(tmp, STORE)
    except OSError as e:
        print("Could not save accounts:", e)


def _key(username):
    return str(username or "").strip().lower()


def _check_name(username):
    name = str(username or "").strip()
    if not 3 <= len(name) <= 16:
        raise ValueError("Username must have 3 to 16 characters.")
    if not all(c.isalnum() or c in "_-" for c in name):
        raise ValueError("Username can use letters, numbers, - and _ only.")
    return name


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def _public(rec):
    return {"name": rec["name"], "elo": rec["elo"], "wins": rec["wins"],
            "losses": rec["losses"], "draws": rec["draws"], "games": rec["games"]}


def _enter(key):
    token = secrets.token_urlsafe(24)
    sessions[token] = key
    _save()
    return {"token": token, **_public(users[key])}


def signup(username, password):
    name = _check_name(username)
    password = str(password or "")
    if len(password) < 6:
        raise ValueError("Password must have at least 6 characters.")
    key = name.lower()
    with lock:
        _load()
        if key in users:
            raise ValueError("That username is already taken.")
        salt = secrets.token_hex(16)
        users[key] = {"name": name, "salt": salt, "hash": _hash(password, salt),
                      "elo": START_ELO, "wins": 0, "losses": 0, "draws": 0,
                      "games": 0, "created": int(time.time())}
        return _enter(key)


def login(username, password):
    key = _key(username)
    with lock:
        _load()
        rec = users.get(key)
        if not rec or not hmac.compare_digest(rec["hash"], _hash(str(password or ""), rec["salt"])):
            raise ValueError("Wrong username or password.")
        return _enter(key)


def account(token):
    with lock:
        _load()
        rec = users.get(sessions.get(str(token or "")))
        return _public(rec) if rec else None


def name_of(token):
    """Return the account name behind a session token, or None."""
    with lock:
        _load()
        rec = users.get(sessions.get(str(token or "")))
        return rec["name"] if rec else None


def public_by_name(name):
    with lock:
        _load()
        rec = users.get(_key(name)) if name else None
        return _public(rec) if rec else None


def elo_of(name):
    with lock:
        _load()
        rec = users.get(_key(name)) if name else None
        return rec["elo"] if rec else None


def logout(token):
    with lock:
        _load()
        if sessions.pop(str(token or ""), None):
            _save()


def expected(elo, other):
    """Elo expected score for elo against other. Gaps above 400 count as 400."""
    diff = max(-400, min(400, other - elo))
    return 1 / (1 + 10 ** (diff / 400))


def apply_result(white, black, score):
    """Rate one game. score is 1 for a White win, 0.5 for a draw, 0 otherwise.

    Returns {name: elo change} for both players.
    """
    with lock:
        _load()
        a, b = users.get(_key(white)), users.get(_key(black))
        if not a or not b or a is b:
            return {}
        exp_a = expected(a["elo"], b["elo"])
        delta_a = round(K_FACTOR * (score - exp_a))
        delta_b = round(K_FACTOR * ((1 - score) - (1 - exp_a)))
        a["elo"] = max(FLOOR_ELO, a["elo"] + delta_a)
        b["elo"] = max(FLOOR_ELO, b["elo"] + delta_b)
        for rec, result in ((a, score), (b, 1 - score)):
            rec["games"] += 1
            if result == 1:
                rec["wins"] += 1
            elif result == 0.5:
                rec["draws"] += 1
            else:
                rec["losses"] += 1
        _save()
        return {a["name"]: delta_a, b["name"]: delta_b}


def leaderboard(limit=20):
    with lock:
        _load()
        rows = sorted(users.values(), key=lambda r: (-r["elo"], -r["games"], r["name"].lower()))
        return [_public(r) for r in rows[:limit]]
