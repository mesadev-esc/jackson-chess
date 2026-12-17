"""Custom game modes (mods): piece rules, a 15x15 half-square board, saved mods.

A custom mode uses a 15x15 lattice of positions. Even coordinates are the centres
of the 64 squares (0 = a8, 14 = h1), and odd coordinates sit on a square edge or
corner, so a piece can start or land between squares.

Mods live in the same saved document as the accounts (accounts.py). They are
always unrated: a mod game never changes elo.
"""
import copy
import html
import re
import secrets
import threading
import time
from math import gcd
from urllib.parse import quote

import accounts

GRID = 15                 # positions per side, even = square centres
MAX_PIECES = 16
MAX_START = 64
MAX_RULES = 64            # move/attack targets per piece and list
MAX_IMAGE = 220_000       # characters in an image data URL
MAX_AUDIO = 220_000       # characters in a sound data URL
MAX_MOD_BYTES = 3_000_000
SOUND_EVENTS = ("select", "move", "capture", "check", "checkmate", "end", "emote")
TONES = ("click", "pop", "thud", "chime", "buzz", "trill")
IMAGE_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/=\s]+$")
IMAGE_TEXT_RE = re.compile(r"^data:image/svg\+xml(;charset=utf-8)?,", re.I)
AUDIO_RE = re.compile(r"^data:audio/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+$")
LETTER_RE = re.compile(r"^[a-z]$")


def _data_length(value):
    return len(value) if isinstance(value, str) else 0


def _bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(value)


def _int(value, default=0, low=-10**9, high=10**9):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))


# --- auto-generated piece pictures ------------------------------------------------

def auto_image(letter, name, black):
    """A made picture for a piece that has no uploaded image."""
    fill = "#182033" if black else "#f7f9ff"
    edge = "#f2b632" if black else "#17213a"
    ink = "#f2b632" if black else "#17213a"
    label = (letter or "?").upper()
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<circle cx="50" cy="50" r="42" fill="{fill}" stroke="{edge}" stroke-width="7"/>'
        f'<text x="50" y="68" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" '
        f'font-size="52" font-weight="900" fill="{ink}">{html.escape(label)}</text>'
        '</svg>'
    )
    return "data:image/svg+xml;charset=utf-8," + quote(svg)


# --- checking a mod ---------------------------------------------------------------

def clean_image(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("A piece image must be a data URL.")
    value = value.strip()
    if len(value) > MAX_IMAGE:
        raise ValueError("A piece image is too big. Use an image under about 150 KB.")
    if not (IMAGE_RE.match(value) or IMAGE_TEXT_RE.match(value)):
        raise ValueError("A piece image must be PNG, JPEG, WebP, GIF or SVG.")
    return value


def _clean_rules(raw, label):
    """Turn the builder's move or attack rules into a safe list."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(label + " rules must be a list.")
    leaps, slides, any_empty = [], [], False
    leap_jump, slide_jump, slide_range = True, False, 0
    for rule in raw[:8]:
        if not isinstance(rule, dict):
            raise ValueError(label + " rule is not valid.")
        kind = str(rule.get("kind") or rule.get("type") or "").lower()
        if kind == "any_empty":
            any_empty = True
        elif kind == "leap":
            jump = _bool(rule.get("jump"), True)
            leap_jump = leap_jump and jump
            for off in rule.get("offsets") or []:
                if not isinstance(off, (list, tuple)) or len(off) != 2:
                    raise ValueError(label + " leap offset is not valid.")
                dx, dy = int(off[0]), int(off[1])
                if not (-14 <= dx <= 14 and -14 <= dy <= 14) or (dx == 0 and dy == 0):
                    raise ValueError(label + " leap offset is outside the board.")
                if (dx, dy) not in leaps:
                    leaps.append((dx, dy))
        elif kind == "slide":
            dirs = rule.get("dirs") or rule.get("offsets") or []
            jump = _bool(rule.get("jump"), False)
            slide_jump = slide_jump or jump
            rng = _int(rule.get("range"), 0, 0, 14)
            if rng:
                slide_range = rng
            for d in dirs:
                if not isinstance(d, (list, tuple)) or len(d) != 2:
                    raise ValueError(label + " slide direction is not valid.")
                dx, dy = int(d[0]), int(d[1])
                if not (-14 <= dx <= 14 and -14 <= dy <= 14) or (dx == 0 and dy == 0):
                    raise ValueError(label + " slide direction is outside the board.")
                g = gcd(abs(dx), abs(dy)) or 1
                d = (dx // g, dy // g)
                if d not in slides:
                    slides.append(d)
        else:
            raise ValueError("Unknown " + label.lower() + " rule: " + kind)
    if len(leaps) + len(slides) > MAX_RULES:
        raise ValueError(label + " has too many targets (limit " + str(MAX_RULES) + ").")
    out = []
    if leaps:
        out.append({"kind": "leap", "offsets": [[dx, dy] for dx, dy in leaps], "jump": leap_jump})
    if slides:
        out.append({"kind": "slide", "dirs": [[dx, dy] for dx, dy in slides],
                    "range": slide_range, "jump": slide_jump})
    if any_empty:
        out.append({"kind": "any_empty"})
    return out


def _clean_piece(letter, raw):
    if not LETTER_RE.match(letter):
        raise ValueError("A piece letter must be one letter a to z.")
    name = str(raw.get("name") or letter.upper()).strip()[:24] or letter.upper()
    upload = clean_image(raw.get("image") or raw.get("upload"))
    if upload:
        white_img = black_img = upload
    else:
        white_img = auto_image(letter, name, False)
        black_img = auto_image(letter, name, True)
    attacks_raw = raw.get("attacks", "same")
    if isinstance(attacks_raw, str):
        attacks = "same" if attacks_raw == "same" else "none"
    else:
        attacks = _clean_rules(attacks_raw, "Attack")
        if not attacks:
            attacks = "none"
    return {
        "letter": letter,
        "name": name,
        "value": _int(raw.get("value"), 0, 0, 100000),
        "royal": _bool(raw.get("royal"), False),
        "mobile": _bool(raw.get("mobile"), True),
        "mirror": _bool(raw.get("mirror"), True),
        "moves": _clean_rules(raw.get("moves"), "Move"),
        "attacks": attacks,
        "custom_image": bool(upload),
        "image_white": white_img,
        "image_black": black_img,
    }


def _clean_sounds(raw):
    out = {}
    if not isinstance(raw, dict):
        return out
    for event in SOUND_EVENTS:
        spec = raw.get(event)
        if not isinstance(spec, dict):
            continue
        audio = spec.get("audio")
        if audio:
            if not isinstance(audio, str) or len(audio) > MAX_AUDIO:
                raise ValueError("A sound file is too big. Use a shorter clip.")
            if not AUDIO_RE.match(audio):
                raise ValueError("A sound file must be MP3, WAV, OGG or WebM data.")
        else:
            audio = None
        tone = spec.get("tone")
        if tone not in TONES:
            tone = None
        if audio or tone:
            out[event] = {"audio": audio, "tone": tone}
    return out


def clean_mod(data):
    """Check a mod sent by the builder. Raises ValueError when it is not valid."""
    if not isinstance(data, dict):
        raise ValueError("The mod is not valid.")
    name = str(data.get("name") or "").strip()
    if not 2 <= len(name) <= 40:
        raise ValueError("Give the game mode a name with 2 to 40 characters.")
    about = str(data.get("about") or "").strip()[:240]
    raw_pieces = data.get("pieces")
    if isinstance(raw_pieces, list):
        raw_pieces = {str(p.get("letter") or "").strip().lower(): p
                      for p in raw_pieces if isinstance(p, dict)}
    if not isinstance(raw_pieces, dict) or not raw_pieces:
        raise ValueError("Add at least one piece.")
    if len(raw_pieces) > MAX_PIECES:
        raise ValueError("A mod can have at most " + str(MAX_PIECES) + " pieces.")
    pieces = {}
    for key, raw in raw_pieces.items():
        letter = str(key or raw.get("letter") or "").strip().lower()
        if not isinstance(raw, dict):
            raise ValueError("A piece is not valid.")
        if letter in pieces:
            raise ValueError("Each piece needs its own letter.")
        pieces[letter] = _clean_piece(letter, raw)
    raw_start = data.get("start")
    if not isinstance(raw_start, list) or not 2 <= len(raw_start) <= MAX_START:
        raise ValueError("Put at least 2 pieces on the starting board (max 64).")
    start, used = [], set()
    for item in raw_start:
        if not isinstance(item, dict):
            raise ValueError("A starting piece is not valid.")
        kind = str(item.get("k") or item.get("letter") or "").strip().lower()
        colour = str(item.get("c") or item.get("colour") or "").strip().lower()
        if colour in ("white", "w"):
            colour = "w"
        elif colour in ("black", "b"):
            colour = "b"
        else:
            raise ValueError("A starting piece needs colour w or b.")
        if kind not in pieces:
            raise ValueError("A starting piece uses an unknown piece letter: " + kind)
        x, y = _int(item.get("x"), -1, -99, 99), _int(item.get("y"), -1, -99, 99)
        if not (0 <= x < GRID and 0 <= y < GRID):
            raise ValueError("A starting piece is outside the board.")
        if (x, y) in used:
            raise ValueError("Two starting pieces are on the same position.")
        used.add((x, y))
        start.append({"k": kind, "c": colour, "x": x, "y": y})
    for colour, label in (("w", "White"), ("b", "Black")):
        if not any(row["c"] == colour and pieces[row["k"]]["royal"] for row in start):
            raise ValueError(label + " needs a royal piece on the starting board.")
    sounds = _clean_sounds(data.get("sounds"))
    mod = {
        "name": name,
        "about": about,
        "pieces": pieces,
        "start": start,
        "sounds": sounds,
        "unranked": True,
    }
    if json_size(mod) > MAX_MOD_BYTES:
        raise ValueError("The mod is too big. Use smaller images or sound clips.")
    return mod


def json_size(obj):
    import json
    return len(json.dumps(obj))


# --- saved mods --------------------------------------------------------------------

def _save_accounts():
    accounts._save()


def exists(mid):
    with accounts.lock:
        accounts._load()
        return str(mid or "") in accounts.mods


def get(mid):
    """A full saved mod, or None."""
    with accounts.lock:
        accounts._load()
        rec = accounts.mods.get(str(mid or ""))
        return copy.deepcopy(rec) if rec else None


def _public(rec):
    return {"id": rec["id"], "name": rec["name"], "author": rec["author"],
            "about": rec.get("about", ""), "updated": rec.get("updated", 0),
            "unranked": True}


def listing(auth=None):
    """All custom modes for the lobby. Adds pinned and mine for the player."""
    with accounts.lock:
        accounts._load()
        name = accounts.name_of(auth)
        key = accounts._key(name) if name else None
        rec = accounts.users.get(key) if key else None
        pinned = list(rec.get("pinned", [])) if rec else []
        rows = []
        for rec in accounts.mods.values():
            row = _public(rec)
            row["pinned"] = rec["id"] in pinned
            row["mine"] = bool(key and rec.get("author_key") == key)
            rows.append(row)
        rows.sort(key=lambda r: (not r["pinned"], r["name"].lower()))
        return {"mods": rows, "pinned": pinned}


def save_mod(token, data):
    """Create or update a mod. Only the author can change a saved mod."""
    author = accounts.name_of(token)
    if not author:
        raise ValueError("Log in to save a mod.")
    mod = clean_mod(data)
    wanted = str(data.get("id") or "").strip()
    with accounts.lock:
        accounts._load()
        author_key = accounts._key(author)
        if wanted:
            old = accounts.mods.get(wanted)
            if not old:
                raise ValueError("That saved mod no longer exists.")
            if old.get("author_key") != author_key:
                raise ValueError("That mod belongs to another player.")
            mid = wanted
            created = old.get("created", int(time.time()))
        else:
            mine = sum(1 for r in accounts.mods.values() if r.get("author_key") == author_key)
            if mine >= 30:
                raise ValueError("You already have 30 saved mods. Delete one first.")
            mid = secrets.token_hex(4)
            while mid in accounts.mods:
                mid = secrets.token_hex(4)
            created = int(time.time())
        now = int(time.time())
        mod.update({"id": mid, "author": author, "author_key": author_key,
                    "created": created, "updated": now, "version": 1})
        accounts.mods[mid] = mod
        _save_accounts()
        return {"id": mid, "mod": copy.deepcopy(mod)}


def delete_mod(token, mid):
    author = accounts.name_of(token)
    if not author:
        raise ValueError("Log in first.")
    with accounts.lock:
        accounts._load()
        rec = accounts.mods.get(str(mid or ""))
        if not rec:
            raise ValueError("That saved mod no longer exists.")
        if rec.get("author_key") != accounts._key(author):
            raise ValueError("That mod belongs to another player.")
        del accounts.mods[str(mid)]
        for user in accounts.users.values():
            if str(mid) in user.get("pinned", []):
                user["pinned"].remove(str(mid))
        _save_accounts()
    return {"ok": True}


def start_pieces(mod):
    """Starting pieces for a new mod game, with stable ids."""
    return [{"id": i, "k": row["k"], "c": row["c"], "x": row["x"], "y": row["y"]}
            for i, row in enumerate(mod["start"])]


# --- playing a mod -----------------------------------------------------------------

class ModPosition:
    """A position in a custom mode. Coordinates are 0..14 on each side."""
    custom = True

    def __init__(self, mod, pieces, white=True, halfmove=0, fullmove=1):
        self.mod = mod
        self.pieces = [dict(p) for p in pieces]
        self.white = white
        self.halfmove = halfmove
        self.fullmove = fullmove
        self.castling = ""
        self.ep = None
        self._occ = {(p["x"], p["y"]): p for p in self.pieces}
        self._attack_cache = {}
        self._legal = None

    @property
    def board(self):
        """64-letter view of the pieces that sit on square centres."""
        b = ["."] * 64
        for p in self.pieces:
            if p["x"] % 2 == 0 and p["y"] % 2 == 0:
                sq = (p["y"] // 2) * 8 + p["x"] // 2
                b[sq] = p["k"].upper() if p["c"] == "w" else p["k"]
        return b

    def pieces_view(self):
        return [{"id": p["id"], "k": p["k"], "c": p["c"], "x": p["x"], "y": p["y"]}
                for p in self.pieces]

    def _cfg(self, p):
        return self.mod["pieces"][p["k"]]

    def _rules(self, p, mode):
        cfg = self._cfg(p)
        if mode == "move":
            return cfg["moves"] if cfg.get("mobile", True) else []
        attacks = cfg.get("attacks", "same")
        if attacks == "same":
            return cfg["moves"] if cfg.get("mobile", True) else []
        if attacks == "none":
            return []
        return attacks

    def _path_clear(self, x, y, dx, dy, step):
        g = gcd(abs(dx), abs(dy)) or 1
        sx, sy = dx // g, dy // g
        for k in range(1, g):
            if (x + sx * k * step, y + sy * k * step) in self._occ:
                return False
        return True

    def _targets(self, p, mode):
        """Set of lattice points this piece can move to (mode move) or attack."""
        cfg = self._cfg(p)
        black_mirror = p["c"] == "b" and cfg.get("mirror", True)
        x0, y0 = p["x"], p["y"]
        out = set()
        occ = self._occ

        def maybe_add(tx, ty, rule_mode):
            if not (0 <= tx < GRID and 0 <= ty < GRID):
                return False
            dest = occ.get((tx, ty))
            if mode == "move":
                if dest is None:
                    out.add((tx, ty))
            else:  # attack squares may be empty or hold an enemy, never our own piece
                if dest is None or dest["c"] != p["c"]:
                    out.add((tx, ty))
            return True

        for rule in self._rules(p, mode):
            kind = rule.get("kind")
            if kind == "any_empty":
                if mode == "move":
                    # the Jackson jump lands on empty square centres only
                    out.update((x, y) for x in range(0, GRID, 2) for y in range(0, GRID, 2)
                               if (x, y) not in occ)
                else:
                    own = {k for k, v in occ.items() if v["c"] == p["c"]}
                    out.update((x, y) for x in range(GRID) for y in range(GRID)
                               if (x, y) not in own)
                continue
            if kind == "leap":
                jump = rule.get("jump", True)
                for off in rule.get("offsets") or []:
                    dx, dy = int(off[0]), int(off[1])
                    if black_mirror:
                        dy = -dy
                    if not jump and not self._path_clear(x0, y0, dx, dy, 1):
                        continue
                    maybe_add(x0 + dx, y0 + dy, mode)
            elif kind == "slide":
                jump = rule.get("jump", False)
                rng = int(rule.get("range") or 0) or 14
                for d in rule.get("dirs") or []:
                    dx, dy = int(d[0]), int(d[1])
                    if black_mirror:
                        dy = -dy
                    for step in range(1, rng + 1):
                        tx, ty = x0 + dx * step, y0 + dy * step
                        if not (0 <= tx < GRID and 0 <= ty < GRID):
                            break
                        dest = occ.get((tx, ty))
                        if dest is None:
                            out.add((tx, ty))
                            continue
                        if dest["c"] != p["c"]:
                            out.add((tx, ty))
                        if not jump:
                            break
        return out

    def _attack_targets(self, p):
        key = p["id"]
        found = self._attack_cache.get(key)
        if found is None:
            found = self._targets(p, "attack")
            self._attack_cache[key] = found
        return found

    def attacked(self, xy, by_white):
        side = "w" if by_white else "b"
        for p in self.pieces:
            if p["c"] != side:
                continue
            if xy in self._attack_targets(p):
                return True
        return False

    def in_check(self, white=None):
        side = "w" if (self.white if white is None else white) else "b"
        enemy = "b" if side == "w" else "w"
        for p in self.pieces:
            if p["c"] != side:
                continue
            if self._cfg(p).get("royal", False):
                if self.attacked((p["x"], p["y"]), enemy == "w"):
                    return True
        return False

    def _pseudo(self):
        side = "w" if self.white else "b"
        occ = self._occ
        out = []
        for p in self.pieces:
            if p["c"] != side or not self._cfg(p).get("mobile", True):
                continue
            for (tx, ty) in sorted(self._targets(p, "move")):
                if (tx, ty) in occ:
                    continue
                out.append({"from": [p["x"], p["y"]], "to": [tx, ty], "id": p["id"],
                            "k": p["k"], "cap": False})
            for (tx, ty) in sorted(self._targets(p, "attack")):
                victim = occ.get((tx, ty))
                if victim is None or victim["c"] == side:
                    continue
                out.append({"from": [p["x"], p["y"]], "to": [tx, ty], "id": p["id"],
                            "k": p["k"], "cap": True})
        return out

    def make(self, move):
        """Return the position after a move. Moves are the dicts from legal_moves."""
        pieces = [dict(p) for p in self.pieces]
        mover = next((p for p in pieces if p["id"] == move["id"]), None)
        if mover is None:
            mover = next(p for p in pieces if [p["x"], p["y"]] == list(move["from"]))
        tx, ty = int(move["to"][0]), int(move["to"][1])
        captured = None
        for p in pieces:
            if p is not mover and p["x"] == tx and p["y"] == ty:
                captured = p
                break
        if captured is not None:
            pieces.remove(captured)
        mover["x"], mover["y"] = tx, ty
        halfmove = 0 if (captured is not None or mover["k"] == "p") else self.halfmove + 1
        return ModPosition(self.mod, pieces, not self.white, halfmove,
                           self.fullmove + (0 if self.white else 1))

    def legal_moves(self):
        if self._legal is not None:
            return self._legal
        mover_white = self.white
        out = []
        for move in self._pseudo():
            child = self.make(move)
            if not child.in_check(mover_white):
                out.append(move)
        self._legal = out
        return out

    def key(self):
        return (tuple(sorted((p["id"], p["k"], p["c"], p["x"], p["y"]) for p in self.pieces)),
                self.white)
