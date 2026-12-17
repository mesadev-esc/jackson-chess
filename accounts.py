"""Accounts: usernames, passwords, sessions, Elo ratings, leaderboard, friends.

Also holds friend requests and game challenges, so a challenge can be viewed and
answered later. Passwords are stored as salted PBKDF2-SHA256 hashes. The whole
document goes through store.py, so it survives a restart and a redeploy.
"""
import hashlib
import hmac
import secrets
import threading
import time

import store

START_ELO = 350
FLOOR_ELO = 100
K_FACTOR = 20          # chess.com moves an established rating by about this much
CHALLENGE_EDGE = 7 * 86400   # a challenge card lasts a week

lock = threading.RLock()
users = {}             # lower-case username -> record
sessions = {}          # token -> lower-case username
challenges = {}        # id -> challenge record
mods = {}              # custom mode id -> saved mod (mods.py)
loaded = False


def _load():
    global loaded
    if loaded:
        return
    loaded = True
    data = store.load()
    if not isinstance(data, dict):
        return
    for key, rec in (data.get("users") or {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("hash"), str):
            rec.setdefault("friends", [])
            rec.setdefault("requests", [])
            rec.setdefault("pinned", [])
            users[key] = rec
    for token, key in (data.get("sessions") or {}).items():
        if key in users:
            sessions[token] = key
    for cid, rec in (data.get("challenges") or {}).items():
        if isinstance(rec, dict) and rec.get("from") in users and rec.get("to") in users:
            challenges[cid] = rec
    for mid, rec in (data.get("mods") or {}).items():
        if isinstance(rec, dict) and isinstance(rec.get("pieces"), dict):
            mods[mid] = rec


def _save():
    store.save({"users": users, "sessions": sessions, "challenges": challenges, "mods": mods})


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
                      "games": 0, "created": int(time.time()),
                      "friends": [], "requests": [], "pinned": []}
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


def leaderboard(limit=20, auth=None):
    """Top players. With auth, every row says how that player relates to you."""
    with lock:
        _load()
        me = sessions.get(str(auth or ""))
        rows = sorted(users.values(), key=lambda r: (-r["elo"], -r["games"], r["name"].lower()))
        out = []
        for rec in rows[:limit]:
            row = _public(rec)
            if me:
                row["relation"] = _relation(me, _key(rec["name"]))
            out.append(row)
        return out


# --- friends ---------------------------------------------------------------

def _relation(me, other):
    """How me sees other: self, friend, incoming, sent or none."""
    if me == other:
        return "self"
    rec = users.get(me)
    if not rec:
        return "none"
    if other in rec["friends"]:
        return "friend"
    if other in rec["requests"]:
        return "incoming"
    if me in users[other]["requests"]:
        return "sent"
    return "none"


def _logged_in(token):
    key = sessions.get(str(token or ""))
    rec = users.get(key)
    if not rec:
        raise ValueError("Log in first.")
    return key, rec


def _other_name(token, name):
    me_key, me = _logged_in(token)
    other = users.get(_key(name))
    if not other:
        raise ValueError("No player with that name.")
    return me_key, me, _key(other["name"]), other


def friends_of(token):
    """Your friends and the requests that wait for you or for them."""
    with lock:
        _load()
        key, me = _logged_in(token)
        friends = [dict(_public(users[k]), relation="friend")
                   for k in me["friends"] if k in users]
        incoming = [dict(_public(users[k]), relation="incoming") for k in me["requests"] if k in users]
        outgoing = [dict(_public(users[k]), relation="sent")
                    for k in users if key in users[k]["requests"]]
        friends.sort(key=lambda r: r["name"].lower())
        return {"friends": friends, "incoming": incoming, "outgoing": outgoing}


def friend_request(token, name):
    """Ask a player to be friends. If they asked you first, you become friends."""
    with lock:
        _load()
        my_key, me, other_key, other = _other_name(token, name)
        rel = _relation(my_key, other_key)
        if rel == "self":
            raise ValueError("That is you.")
        if rel == "friend":
            raise ValueError("You are already friends with " + other["name"] + ".")
        if rel == "sent":
            raise ValueError("You already asked " + other["name"] + ".")
        if rel == "incoming":
            return friend_answer(token, other["name"], True)
        other["requests"].append(my_key)
        _save()
        return {"relation": "sent"}


def friend_answer(token, name, accept):
    """Accept or decline a friend request that another player sent to you."""
    with lock:
        _load()
        my_key, me, other_key, other = _other_name(token, name)
        if other_key not in me["requests"]:
            raise ValueError("That request is gone.")
        me["requests"].remove(other_key)
        if accept:
            if other_key not in me["friends"]:
                me["friends"].append(other_key)
            if my_key not in other["friends"]:
                other["friends"].append(my_key)
        _save()
        return {"relation": "friend" if accept else "none"}


def friend_cancel(token, name):
    """Take back a friend request that you sent."""
    with lock:
        _load()
        my_key, me, other_key, other = _other_name(token, name)
        if my_key in other["requests"]:
            other["requests"].remove(my_key)
            _save()
        return {"relation": "none"}


def friend_remove(token, name):
    with lock:
        _load()
        my_key, me, other_key, other = _other_name(token, name)
        for rec, gone in ((me, other_key), (other, my_key)):
            if gone in rec["friends"]:
                rec["friends"].remove(gone)
        _save()
        return {"relation": "none"}


# --- challenges ------------------------------------------------------------

def challenge_new(token, name, variant="jackson"):
    """Invite a friend to a game. You play White. Built-in modes are rated; mods are not."""
    with lock:
        _load()
        my_key, me, other_key, other = _other_name(token, name)
        if my_key != other_key and other_key not in me["friends"]:
            raise ValueError("You can challenge your friends only.")
        if my_key == other_key:
            raise ValueError("That is you.")
        for card in challenges.values():
            if (card.get("state") == "pending" and card["from"] == my_key
                    and card["to"] == other_key):
                raise ValueError("You already challenged " + other["name"] + ".")
        cid = secrets.token_hex(6)
        challenges[cid] = {"id": cid, "from": my_key, "to": other_key, "state": "pending",
                           "code": None, "seats": {}, "variant": variant,
                           "created": int(time.time())}
        _save()
        return {"id": cid}


def _card(card, key):
    """One challenge card, seen from the player who asked (key is my_key)."""
    mine = card["from"] == key
    other = users.get(card["to"] if mine else card["from"])
    out = {"id": card["id"], "state": card.get("state", "pending"),
           "created": card.get("created", 0), "mine": mine,
           "variant": card.get("variant", "jackson"),
           "name": other["name"] if other else "?",
           "elo": other["elo"] if other else START_ELO}
    if card.get("state") == "accepted":
        out["code"] = card.get("code")
        out["token"] = (card.get("seats") or {}).get(key)
    return out


def challenges_of(token):
    """Challenge cards waiting for you and the ones you sent."""
    with lock:
        _load()
        key, me = _logged_in(token)
        now = int(time.time())
        for cid in [c for c, r in challenges.items()
                    if now - int(r.get("created", 0)) > CHALLENGE_EDGE]:
            del challenges[cid]
        incoming, outgoing = [], []
        for card in challenges.values():
            if card["to"] == key:
                incoming.append(_card(card, key))
            elif card["from"] == key:
                outgoing.append(_card(card, key))
        incoming.sort(key=lambda c: -c["created"])
        outgoing.sort(key=lambda c: -c["created"])
        return {"incoming": incoming, "outgoing": outgoing}


def challenge_answer(token, cid, accept):
    """Accept or decline a challenge that was sent to you.

    Returns the two player names and keys when accepted, else None.
    """
    with lock:
        _load()
        key, me = _logged_in(token)
        card = challenges.get(str(cid or ""))
        if not card or card["to"] != key or card.get("state") != "pending":
            raise ValueError("That challenge is no longer open.")
        if not accept:
            del challenges[str(cid)]
            _save()
            return None
        card["state"] = "accepted"
        _save()
        return {"from_key": card["from"], "from": users[card["from"]]["name"],
                "to_key": card["to"], "to": users[card["to"]]["name"],
                "variant": card.get("variant", "jackson")}


def challenge_attach(cid, code, seats):
    """Save the game code and both seat tokens on an accepted challenge."""
    with lock:
        _load()
        card = challenges.get(str(cid or ""))
        if not card:
            return
        card["code"], card["seats"] = code, seats
        _save()


def challenge_drop(cid):
    """Forget a challenge, for example when its game is over."""
    with lock:
        _load()
        if challenges.pop(str(cid or ""), None):
            _save()


def challenge_cancel(token, cid):
    """Take back a challenge that you sent, or dismiss one you were sent."""
    with lock:
        _load()
        key, me = _logged_in(token)
        card = challenges.get(str(cid or ""))
        if card and key in (card["from"], card["to"]) and card.get("state") == "pending":
            del challenges[str(cid)]
            _save()
        return {"ok": True}


def mod_pin(token, mid, pin=True):
    """Put a custom mode in the game-mode drop-down, or take it out."""
    with lock:
        _load()
        key, me = _logged_in(token)
        mid = str(mid or "")
        pinned = me.setdefault("pinned", [])
        if pin:
            if mid not in pinned:
                pinned.append(mid)
        elif mid in pinned:
            pinned.remove(mid)
        _save()
        return {"pinned": list(pinned)}
