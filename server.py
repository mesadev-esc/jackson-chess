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
import coaches
import rules
import store

PORT = int(os.environ.get("PORT", "8000"))
HOST = "0.0.0.0"
PAGE = Path(__file__).with_name("index.html")
games = {}
lock = threading.Lock()


EMOTES = ("👍", "😂", "😮", "😢", "😡", "👋")
EMOTE_GAP = 0.4      # seconds between two emotes from the same seat


class Game:
    def __init__(self, level=None, variant="jackson", coach=None):
        self.level = level
        self.coach = coach
        self.variant = variant
        self.pos = rules.Position(rules.start_board(variant))
        self.history = [self.pos.key()]
        self.boards = ["".join(self.pos.board)]
        self.lasts = [None]
        self.states = [self.pos]
        self.players = {}
        self.users = {}
        self.rated = None
        self.over = None
        self.last = None
        self.engine = None
        self.challenge = None
        self.touched = time.time()
        # coach game state
        self.said = []
        self.advice = []
        self.stamp = 0
        self.pending = None
        self.evaluator = None
        self.next_milo = 2
        self.milo_seen = False
        self.ended = False
        # emotes: [seq, colour, emoji, time]
        self.emotes = []

    def seat(self, colour, user=None):
        token = secrets.token_hex(12)
        self.players[token] = colour
        self.users[token] = user
        return token

    def apply(self, move):
        self.pos = self.pos.make(move)
        self.history.append(self.pos.key())
        self.boards.append("".join(self.pos.board))
        self.lasts.append([move[0], move[1]])
        self.states.append(self.pos)
        self.last = [move[0], move[1]]
        self.over = rules.result(self.pos, self.history)
        self.rate()
        self.touched = time.time()

    def say(self, speaker, text):
        """Add a coach line. Returns True when the game state changed."""
        if not text:
            return False
        self.stamp += 1
        self.said.append({"id": self.stamp, "from": speaker, "text": text})
        del self.said[:-12]
        return True

    def advice_add(self, move, text):
        self.stamp += 1
        self.advice.append({"id": self.stamp, "move": list(move), "text": text})
        del self.advice[:-8]

    def pending_coach(self):
        """Turn the ready review of the player's last move into a coach line, if any."""
        job = self.pending
        self.pending = None
        if not job:
            return False
        if self.over or self.coach in (None, "milo"):
            return False
        before, after, player_white, move, lost, label = job
        if "".join(after.board) != "".join(self.pos.board):
            return False
        kind, text = coaches.comment(self.coach, self.pos, player_white, before, move,
                                      lost, label)
        return self.say(self.coach, text)

    def milo_moment(self):
        """Milo may show up when it is the player's turn. Returns True when he did."""
        if self.coach in (None, "milo") or self.over or not self.players:
            return False
        if self.pos.white != (next(iter(self.players.values())) == "w"):
            return False  # only when the player is to move
        ply = (self.pos.fullmove - 1) * 2 + (0 if self.pos.white else 1)
        if ply < self.next_milo:
            return False
        move, text = coaches.milo_move(self.pos, self.coach, ply)
        if not text:
            self.next_milo = ply + 1
            return False
        self.milo_seen = True
        self.next_milo = ply + 4
        self.advice_add(move, text)
        return self.say("milo", text)

    def finish_coach(self):
        """The coach's last word, once the game is over."""
        if self.coach in (None, "milo") or self.ended or not self.players:
            return False
        self.ended = True
        player = next(iter(self.players.values()))
        if "White wins" in self.over:
            outcome = "win" if player == "w" else "lose"
        elif "Black wins" in self.over:
            outcome = "win" if player == "b" else "lose"
        else:
            outcome = "draw"
        return self.say("end", coaches.end_line(self.coach, outcome, self.over))

    def rate(self):
        """Rate an online game between two logged-in players. Bots are not rated."""
        if self.rated is not None or self.level is not None or self.coach is not None or not self.over:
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
        ready = self.level is not None or self.coach is not None or len(self.players) == 2
        mine = ready and not self.over and colour == turn
        user = self.users.get(token)
        other = next((t for t in self.players if t != token), None)
        rival = self.users.get(other) if other else None
        view = {"board": "".join(self.pos.board), "you": colour, "turn": turn,
                "ready": ready, "over": self.over, "last": self.last,
                "variant": self.variant, "mode": rules.VARIANTS[self.variant],
                "check": self.pos.in_check(), "engine": self.engine,
                "computer": self.level is not None or self.coach is not None,
                "coach": self.coach, "emotes": [e for e in self.emotes if e[1] != colour],
                "can_undo": bool(self.coach and self.coach != "milo" and not self.over
                                 and not self.pending and len(self.history) >= 2
                                 and turn == colour),
                "moves": self.pos.legal_moves() if mine else [],
                "you_name": user, "elo": accounts.elo_of(user),
                "rival": accounts.public_by_name(rival),
                "change": (self.rated or {}).get(user)}
        if self.coach:
            self.pending_coach()
            if self.coach != "milo" and mine:
                self.milo_moment()
            if self.over:
                self.finish_coach()
            view["said"] = list(self.said)
            view["advice"] = list(self.advice) if self.coach != "milo" and mine else []
        return view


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


def coach_turn(game):
    pos = game.pos
    move = coaches.pick(pos, game.coach)
    with lock:
        if game.pos is pos and not game.over and move:
            game.apply(move)


def review_turn(game, before, after, move, player_white):
    """Work out how good the player's move was, in the background."""
    if not game.evaluator:
        game.evaluator = coaches.Evaluator(game)
    game.evaluator.start(before, after, move, player_white)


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
    if action == "coaches":
        return coaches.info()
    if action == "hint":
        # A hint takes a moment to work out, so the game lock is let go while the
        # engine thinks. The hint is only kept if the game is still in the same spot.
        with lock:
            code = str(data.get("code", "")).upper()
            game, token = games.get(code), data.get("token")
            if not game or token not in game.players:
                raise ValueError("You are not in this game")
            if not game.coach or game.coach not in coaches.ORDER:
                raise ValueError("Only coaches give hints")
            if game.over or game.players[token] != ("w" if game.pos.white else "b"):
                raise ValueError("Wait for your turn")
            pos = game.pos
            board = "".join(pos.board)
        found = coaches.hint(pos)
        if not found:
            raise ValueError("No move to suggest")
        text = coaches.hint_text(game.coach, board, found["move"])
        with lock:
            if not game.over and game.pos is pos and "".join(game.pos.board) == board:
                game.advice_add(found["move"], text)
                game.say(game.coach, text)
            return game.view(token)
    with lock:
        if action == "new":
            for code in [c for c, g in games.items() if time.time() - g.touched > 86400]:
                del games[code]
            level = data.get("level")
            if level not in (None, "easy", "medium", "hard"):
                raise ValueError("Unknown level")
            coach = data.get("coach")
            if coach is not None and (coach not in coaches.ORDER or level is not None):
                raise ValueError("Unknown coach")
            variant = data.get("variant") or "jackson"
            if variant not in rules.VARIANTS:
                raise ValueError("Unknown game mode")
            code = new_code()
            games[code] = game = Game(level, variant, coach)
            if coach:
                game.say("coach", coaches.greeting(game.coach))
            return {"code": code, "token": game.seat("w", accounts.name_of(data.get("auth")))}
        code = str(data.get("code", "")).upper()
        game = games.get(code)
        if not game:
            raise ValueError("No game with that code")
        if action == "join":
            if game.level or game.coach or len(game.players) >= 2:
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
            if game.coach:
                game.finish_coach()
            return game.view(token)
        if action == "move":
            wanted = data.get("move")
            move = next((m for m in game.view(token)["moves"] if list(m) == wanted), None)
            if not move:
                raise ValueError("That move is not allowed")
            colour = game.players[token]
            before = game.pos
            game.apply(move)
            if game.coach and game.coach != "milo" and not game.over and len(game.players) == 1:
                after = game.pos
                game.advice = []
                if game.evaluator:
                    game.evaluator.stop()
                threading.Thread(target=review_turn,
                                 args=(game, before, after, move, colour == "w"), daemon=True).start()
                threading.Thread(target=coach_turn, args=(game,), daemon=True).start()
            elif game.coach and len(game.players) == 1 and game.over:
                game.finish_coach()
            if game.level and not game.over:
                threading.Thread(target=computer_turn, args=(game,), daemon=True).start()
            return game.view(token)
        if action == "undo":
            if not game.coach or game.coach == "milo":
                raise ValueError("Only coaches allow take backs")
            if game.over or len(game.players) != 1 or len(game.history) < 2:
                raise ValueError("Nothing to take back")
            if game.players[token] != ("w" if game.pos.white else "b"):
                raise ValueError("Wait for your turn")
            # go back to the player's last position: the player's move and the coach's reply
            back = 2 if (len(game.history) - 1) % 2 == 0 else 1
            if len(game.history) - 1 < back:
                back = len(game.history) - 1
            for _ in range(back):
                game.history.pop()
                game.boards.pop()
                game.lasts.pop()
                game.states.pop()
            game.pos = game.states[-1]
            game.over = None
            game.last = game.lasts[-1]
            game.pending = None
            if game.evaluator:
                game.evaluator.stop()
            game.advice = []
            game.say(game.coach, "No problem. Take it back and try again.")
            return game.view(token)
        if action == "emote":
            emoji = data.get("emoji")
            if emoji not in EMOTES:
                raise ValueError("Unknown emote")
            now = time.time()
            if any(e[1] == game.players[token] and now - e[3] < EMOTE_GAP for e in game.emotes):
                raise ValueError("Slow down")
            game.stamp += 1
            game.emotes.append([game.stamp, game.players[token], emoji, now])
            del game.emotes[:-8]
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
