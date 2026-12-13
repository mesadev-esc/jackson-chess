"""Jackson Chess web server. Run with: python server.py"""
import json
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import accounts
import ai
import rules
import store

PORT = int(os.environ.get("PORT", "8000"))
HOST = "0.0.0.0"
PAGE = Path(__file__).with_name("index.html")
games = {}
lock = threading.Lock()


class Game:
    def __init__(self, level=None, variant="jackson"):
        self.level = level
        self.variant = variant
        self.pos = rules.Position(rules.start_board(variant))
        self.history = [self.pos.key()]
        self.players = {}
        self.users = {}
        self.rated = None
        self.over = None
        self.last = None
        self.engine = None
        self.challenge = None
        self.touched = time.time()

    def seat(self, colour, user=None):
        token = secrets.token_hex(12)
        self.players[token] = colour
        self.users[token] = user
        return token

    def apply(self, move):
        self.pos = self.pos.make(move)
        self.history.append(self.pos.key())
        self.last = [move[0], move[1]]
        self.over = rules.result(self.pos, self.history)
        self.rate()
        self.touched = time.time()

    def rate(self):
        """Rate an online game between two logged-in players. Bots are not rated."""
        if self.rated is not None or self.level is not None or not self.over:
            return
        score = outcome(self.over)
        seats = {colour: self.users.get(token) for token, colour in self.players.items()}
        white, black = seats.get("w"), seats.get("b")
        if score is None or not white or not black:
            return
        self.rated = accounts.apply_result(white, black, score) or None
        if self.challenge:
            accounts.challenge_drop(self.challenge)
            self.challenge = None

    def view(self, token):
        colour = self.players[token]
        turn = "w" if self.pos.white else "b"
        ready = self.level is not None or len(self.players) == 2
        mine = ready and not self.over and colour == turn
        user = self.users.get(token)
        other = next((t for t in self.players if t != token), None)
        rival = self.users.get(other) if other else None
        return {"board": "".join(self.pos.board), "you": colour, "turn": turn,
                "ready": ready, "over": self.over, "last": self.last,
                "variant": self.variant, "mode": rules.VARIANTS[self.variant],
                "check": self.pos.in_check(), "engine": self.engine,
                "computer": self.level is not None,
                "moves": self.pos.legal_moves() if mine else [],
                "you_name": user, "elo": accounts.elo_of(user),
                "rival": accounts.public_by_name(rival),
                "change": (self.rated or {}).get(user)}


def outcome(text):
    """Turn a result message into a White score: 1 win, 0.5 draw, 0 loss."""
    if not text:
        return None
    if text.startswith("Draw"):
        return 0.5
    if "White wins" in text:
        return 1.0
    if "Black wins" in text:
        return 0.0
    return None


def computer_turn(game):
    pos = game.pos
    move, engine = ai.choose(pos, game.level)
    with lock:
        if game.pos is pos and not game.over:
            game.engine = engine
            game.apply(move)


def new_code():
    code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(4))
    while code in games:
        code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(4))
    return code


def start_challenge(cid, first, second, variant="jackson"):
    """Open the rated game an accepted challenge asked for."""
    with lock:
        code = new_code()
        games[code] = game = Game(None, variant)
        game.challenge = cid
        seats = {first["key"]: game.seat("w", first["name"]),
                 second["key"]: game.seat("b", second["name"])}
    accounts.challenge_attach(cid, code, seats)
    return {"code": code, "token": seats[second["key"]]}


def handle(action, data):
    if action == "signup":
        return accounts.signup(data.get("username"), data.get("password"))
    if action == "login":
        return accounts.login(data.get("username"), data.get("password"))
    if action == "logout":
        accounts.logout(data.get("auth"))
        return {"ok": True}
    if action == "me":
        return {"account": accounts.account(data.get("auth"))}
    if action == "leaderboard":
        return {"rows": accounts.leaderboard(auth=data.get("auth"))}
    if action == "friends":
        return accounts.friends_of(data.get("auth"))
    if action == "friend":
        return accounts.friend_request(data.get("auth"), data.get("name"))
    if action == "friend-answer":
        return accounts.friend_answer(data.get("auth"), data.get("name"), bool(data.get("accept")))
    if action == "friend-cancel":
        return accounts.friend_cancel(data.get("auth"), data.get("name"))
    if action == "friend-remove":
        return accounts.friend_remove(data.get("auth"), data.get("name"))
    if action == "challenge":
        variant = data.get("variant") or "jackson"
        if variant not in rules.VARIANTS:
            raise ValueError("Unknown game mode")
        return accounts.challenge_new(data.get("auth"), data.get("name"), variant)
    if action == "challenges":
        return accounts.challenges_of(data.get("auth"))
    if action == "challenge-answer":
        auth, cid = data.get("auth"), str(data.get("id") or "")
        if data.get("accept"):
            open_game = accounts.challenge_answer(auth, cid, True)
            return start_challenge(cid, {"key": open_game["from_key"], "name": open_game["from"]},
                                   {"key": open_game["to_key"], "name": open_game["to"]},
                                   open_game["variant"])
        accounts.challenge_answer(auth, cid, False)
        return {"ok": True}
    if action == "challenge-cancel":
        return accounts.challenge_cancel(data.get("auth"), str(data.get("id") or ""))
    with lock:
        if action == "new":
            for code in [c for c, g in games.items() if time.time() - g.touched > 86400]:
                del games[code]
            level = data.get("level")
            if level not in (None, "easy", "medium", "hard"):
                raise ValueError("Unknown level")
            variant = data.get("variant") or "jackson"
            if variant not in rules.VARIANTS:
                raise ValueError("Unknown game mode")
            code = new_code()
            games[code] = game = Game(level, variant)
            return {"code": code, "token": game.seat("w", accounts.name_of(data.get("auth")))}
        code = str(data.get("code", "")).upper()
        game = games.get(code)
        if not game:
            raise ValueError("No game with that code")
        if action == "join":
            if game.level or len(game.players) >= 2:
                raise ValueError("That game is full")
            user = accounts.name_of(data.get("auth"))
            if user and user in game.users.values():
                raise ValueError("You cannot join your own game")
            return {"code": code, "token": game.seat("b", user)}
        token = data.get("token")
        if token not in game.players:
            raise ValueError("You are not in this game")
        if action == "state":
            return game.view(token)
        if action == "resign" and not game.over:
            game.over = ("White" if game.players[token] == "b" else "Black") + " wins by resignation."
            game.rate()
            return game.view(token)
        if action == "move":
            wanted = data.get("move")
            move = next((m for m in game.view(token)["moves"] if list(m) == wanted), None)
            if not move:
                raise ValueError("That move is not allowed")
            game.apply(move)
            if game.level and not game.over:
                threading.Thread(target=computer_turn, args=(game,), daemon=True).start()
            return game.view(token)
        raise ValueError("Unknown action")


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status, body, kind="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # The page may be hosted on another site (for example Vercel) and call this server.
        # Login uses a token in the request, not a cookie, so any origin may call here.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        """Answer the check a browser sends before a JSON POST to another domain."""
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def _api(self, action, data):
        try:
            self._reply(200, json.dumps(handle(action, data)).encode())
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            self._reply(400, json.dumps({"error": str(e)}).encode())

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            try:
                self._reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._reply(500, b"index.html is missing", "text/plain; charset=utf-8")
        elif url.path in ("/api/state", "/api/me", "/api/leaderboard"):
            self._api(url.path.removeprefix("/api/"),
                      {k: v[0] for k, v in parse_qs(url.query).items()})
        elif url.path == "/health":
            self._reply(200, json.dumps({"ok": True, "data": store.status()}).encode())
        else:
            self._reply(404, b'{"error":"Not found"}')

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 8192:
                raise ValueError
            data = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, json.JSONDecodeError):
            return self._reply(400, b'{"error":"Bad request"}')
        self._api(self.path.removeprefix("/api/"), data)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    print("Jackson Chess")
    print(f"  Listening on {HOST}:{PORT}")
    print("  Stockfish:", ai.stockfish.path or "NOT FOUND (Jackson engine will be used)")
    print("  Data:", store.backend(), flush=True)
    store.load()
    print("  Data check:", json.dumps(store.status()), flush=True)
    Server((HOST, PORT), Handler).serve_forever()
