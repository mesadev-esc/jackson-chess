"""Jackson Chess web server. Run with: python server.py"""
import json
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import accounts
import ai
import coaches
import mods
import rules
import store

PORT = int(os.environ.get("PORT", "8000"))
HOST = "0.0.0.0"
PAGE = Path(__file__).with_name("index.html")
PAGE_BUILDER = Path(__file__).with_name("builder.html")
MAX_BODY = 4_000_000  # saves a custom mode with images and sounds
games = {}
lock = threading.Lock()


EMOTES = ("👍", "😂", "😮", "😢", "😡", "👋")
EMOTE_GAP = 0.4      # seconds between two emotes from the same seat


class Game:
    def __init__(self, level=None, variant="jackson", coach=None, adaptive=True, tone="balanced",
                 player_elo=350, mod=None):
        self.level = level
        self.coach = coach
        self.variant = variant
        self.mod = mod or None
        self.mod_id = self.mod["id"] if self.mod else None
        if self.mod:
            self.pos = mods.ModPosition(self.mod, mods.start_pieces(self.mod))
        else:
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
        self.last_event = None
        self.engine = None
        self.challenge = None
        self.rematch = None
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
        self.adaptive = bool(adaptive)
        self.tone = tone if tone in coaches.TONE_NAMES else "balanced"
        self.player_elo = player_elo or 350
        self.bias = 0.0
        self.eval = 0
        self.nudge = None
        self.review = []
        self.last_review = None
        self.summary = None
        self.retry_mode = None
        self.was_retry = False
        # emotes: [seq, colour, emoji, time]
        self.emotes = []

    def seat(self, colour, user=None):
        token = secrets.token_hex(12)
        self.players[token] = colour
        self.users[token] = user
        return token

    def apply(self, move):
        if self.mod_id:
            captured = bool(move.get("cap"))
            self.pos = self.pos.make(move)
            self.history.append(self.pos.key())
            self.boards.append("".join(self.pos.board))
            self.lasts.append([move["from"], move["to"]])
            self.states.append(self.pos)
            self.last = [move["from"], move["to"]]
            self.over = rules.result(self.pos, self.history)
            if self.over:
                self.last_event = "checkmate" if self.over.startswith("Checkmate") else "end"
            elif self.pos.in_check():
                self.last_event = "check"
            else:
                self.last_event = "capture" if captured else "move"
        else:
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

    def advice_add(self, move, text, speaker=None):
        self.stamp += 1
        self.advice.append({"id": self.stamp, "move": list(move), "text": text,
                            "from": speaker or self.coach})
        del self.advice[:-8]

    def pending_coach(self):
        """Turn the ready review of the player's last move into a coach line, if any."""
        job = self.pending
        self.pending = None
        if not job:
            return False
        if self.coach in (None, "milo"):
            return False
        before, after, player_white, move, lost, label, best, ply = job
        now = len(self.history) - 1
        if now - ply not in (0, 1):
            return False  # an old move, for example after a take back
        retrying = self.was_retry
        self.was_retry = False
        if label in ("Brilliant", "Best"):
            self.bias = min(4.0, self.bias + 0.5)
        elif label == "Inaccuracy":
            self.bias = max(-4.0, self.bias - 0.5)
        elif label in ("Mistake", "Blunder"):
            self.bias = max(-4.0, self.bias - 1.0)
        if retrying and label in ("Brilliant", "Best", "Good"):
            text = coaches.retry_ok(self.coach) + " (" + label + ")"
        else:
            kind, text = coaches.comment(self.coach, after, player_white, before, move, lost,
                                         label, player_elo=self.player_elo, tone=self.tone)
        entry = {"move": list(move), "label": label, "lost": lost,
                 "best": list(best) if best else None, "ply": ply, "text": text}
        self.review.append(entry)
        del self.review[:-200]
        self.last_review = entry
        if self.over:
            if self.summary:
                self.summary = coaches.review_summary(self.coach, self.review)
            return False
        return self.say(self.coach, text)

    def offer(self):
        """A retry offer after the player's last move was a Mistake or a Blunder."""
        r = self.last_review
        if not r or self.over or self.retry_mode or self.coach not in coaches.ORDER:
            return None
        if len(self.history) - 1 != r["ply"] + 1:
            return None
        if r["label"] not in ("Mistake", "Blunder"):
            return None
        return {"label": r["label"], "move": r["move"],
                "text": coaches.retry_prompt(self.coach, r["label"])}

    def take_back(self):
        """Undo the player's last move and the coach's reply. False when not possible."""
        if self.over or len(self.history) < 2:
            return False
        # go back to the player's last position: the player's move and the coach's reply
        back = 2 if (len(self.history) - 1) % 2 == 0 else 1
        if len(self.history) - 1 < back:
            back = len(self.history) - 1
        for _ in range(back):
            self.history.pop()
            self.boards.pop()
            self.lasts.pop()
            self.states.pop()
        self.pos = self.states[-1]
        self.over = None
        self.last = self.lasts[-1]
        self.pending = None
        self.last_review = None
        self.retry_mode = None
        self.was_retry = False
        self.advice = []
        self.touched = time.time()
        if self.evaluator:
            self.evaluator.stop()
        return True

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
        self.advice_add(move, text, "milo")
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
        self.summary = coaches.review_summary(self.coach, self.review)
        return self.say("end", coaches.end_line(self.coach, outcome, self.over))

    def rate(self):
        """Rate an online game between two logged-in players. Bots are not rated."""
        if self.mod_id:
            # Custom modes never change elo, but their challenge card still goes away.
            if self.over and self.challenge:
                accounts.challenge_drop(self.challenge)
                self.challenge = None
            return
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
                "variant": self.variant,
                "mode": self.mod["name"] if self.mod_id else rules.VARIANTS[self.variant],
                "mod_id": self.mod_id, "mod_name": self.mod["name"] if self.mod_id else None,
                "pieces": self.pos.pieces_view() if self.mod_id else None,
                "event": self.last_event,
                "check": self.pos.in_check(), "engine": self.engine,
                "computer": self.level is not None or self.coach is not None,
                "coach": self.coach, "emotes": list(self.emotes),
                "can_undo": bool(self.coach and self.coach != "milo" and not self.over
                                 and not self.pending and len(self.history) >= 2
                                 and turn == colour),
                "moves": self.pos.legal_moves() if mine else [],
                "you_name": user, "elo": accounts.elo_of(user),
                "rematch": self.rematch if self.over else None,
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
            if self.coach in coaches.ORDER:
                st = coaches.strength(self.coach, self.player_elo, self.bias, self.adaptive)
                view["coach_elo"] = st["elo"]
                view["adaptive"] = self.adaptive
                view["tone"] = self.tone
                view["eval"] = self.eval
                view["nudge"] = self.nudge if mine and not self.over else None
                view["threats"] = (coaches.threats(self.pos, colour == "w")
                                   if mine and not self.over else [])
                view["offer"] = self.offer()
                view["retry"] = bool(self.retry_mode)
                view["review"] = list(self.review) if self.over else []
                view["summary"] = self.summary if self.over else None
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
    move = coaches.pick(pos, game.coach, game.player_elo, game.bias, game.adaptive)
    with lock:
        if not (game.pos is pos and not game.over and move):
            return
        game.apply(move)
        after = game.pos
    # the evaluation and best move for the player, for the bar and the arrows
    score, best = coaches.evaluate(after)
    with lock:
        if game.pos is after and not game.over:
            game.eval = int(round(score))
            game.nudge = list(best) if best else None


def nudge_turn(game):
    """Evaluation and best move for the player at the start of a coach game."""
    pos = game.pos
    score, best = coaches.evaluate(pos)
    with lock:
        if game.pos is pos and not game.over:
            game.eval = int(round(score))
            game.nudge = list(best) if best else None


def review_turn(game, before, after, move, player_white, ply=0):
    """Work out how good the player's move was, in the background."""
    if not game.evaluator:
        game.evaluator = coaches.Evaluator(game)
    game.evaluator.start(before, after, move, player_white, ply)


def new_code():
    code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(4))
    while code in games:
        code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(4))
    return code


def start_challenge(cid, first, second, variant="jackson"):
    """Open the game an accepted challenge asked for."""
    mod = None
    if variant.startswith("mod:"):
        mod = mods.get(variant[4:])
        if not mod:
            raise ValueError("That custom game mode no longer exists.")
    elif variant not in rules.VARIANTS:
        raise ValueError("Unknown game mode")
    with lock:
        code = new_code()
        games[code] = game = Game(None, variant, mod=mod)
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
    if action == "mods":
        return mods.listing(data.get("auth"))
    if action == "mod":
        found = mods.get(data.get("id"))
        if not found:
            raise ValueError("No custom mode with that id")
        return {"mod": found}
    if action == "mod-save":
        return mods.save_mod(data.get("auth"), data.get("mod"))
    if action == "mod-delete":
        return mods.delete_mod(data.get("auth"), data.get("id"))
    if action == "mod-pin":
        mid = str(data.get("id") or "")
        if not mods.exists(mid):
            raise ValueError("No custom mode with that id")
        return accounts.mod_pin(data.get("auth"), mid, bool(data.get("pin", True)))
    if action == "challenge":
        variant = data.get("variant") or "jackson"
        if variant.startswith("mod:"):
            if not mods.exists(variant[4:]):
                raise ValueError("Unknown game mode")
        elif variant not in rules.VARIANTS:
            raise ValueError("Unknown game mode")
        return accounts.challenge_new(data.get("auth"), data.get("name"), variant)
    if action == "challenges":
        return accounts.challenges_of(data.get("auth"))
    if action == "challenge-answer":
        auth, cid = data.get("auth"), str(data.get("id") or "")
        if data.get("accept"):
            card = next((c for c in accounts.challenges_of(auth)["incoming"]
                         if str(c.get("id")) == cid), None)
            variant = str(card.get("variant", "")) if card else ""
            if variant.startswith("mod:") and not mods.exists(variant[4:]):
                accounts.challenge_cancel(auth, cid)
                raise ValueError("That custom game mode no longer exists.")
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
                game.advice = []
                if game.retry_mode:
                    game.was_retry = True
                    game.retry_mode = None
                game.advice_add(found["move"], text, game.coach)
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
            mod = None
            if variant.startswith("mod:"):
                mod = mods.get(variant[4:])
                if not mod:
                    raise ValueError("Unknown game mode")
            elif variant not in rules.VARIANTS:
                raise ValueError("Unknown game mode")
            if mod and (coach or level is not None):
                raise ValueError("Coach games work with Jackson chess or Standard chess only.")
            tone = data.get("tone") or "balanced"
            if tone not in coaches.TONE_NAMES:
                raise ValueError("Unknown tone")
            adaptive = data.get("adaptive", True)
            if isinstance(adaptive, str):
                adaptive = adaptive.lower() not in ("0", "false", "no", "off", "")
            adaptive = bool(adaptive)
            user = accounts.name_of(data.get("auth"))
            player_elo = accounts.elo_of(user) if user else 350
            code = new_code()
            games[code] = game = Game(level, variant, coach, adaptive=adaptive, tone=tone,
                                      player_elo=player_elo, mod=mod)
            if coach:
                game.say("coach", coaches.greeting(game.coach))
                threading.Thread(target=nudge_turn, args=(game,), daemon=True).start()
            return {"code": code, "token": game.seat("w", user)}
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
            if game.mod_id:
                game.last_event = "end"
            game.rate()
            if game.coach:
                game.finish_coach()
            return game.view(token)
        if action == "rematch":
            if not game.over:
                raise ValueError("The game is not over")
            user = game.users.get(token)
            if game.coach or game.level is not None:
                # a coach or computer game: a fresh game with the same settings
                player_elo = accounts.elo_of(user) if user else game.player_elo
                code = new_code()
                games[code] = fresh = Game(game.level, game.variant, game.coach,
                                           adaptive=game.adaptive, tone=game.tone,
                                           player_elo=player_elo)
                if fresh.coach:
                    fresh.say("coach", coaches.greeting(fresh.coach))
                    threading.Thread(target=nudge_turn, args=(fresh,), daemon=True).start()
                return {"code": code, "token": fresh.seat("w", user)}
            # an online game: one player opens a new game, the other joins it
            other = games.get(game.rematch) if game.rematch else None
            if other and not other.over and len(other.players) < 2:
                if user and user in other.users.values():
                    raise ValueError("That rematch is already yours")
                return {"code": game.rematch, "token": other.seat("b", user)}
            code = new_code()
            games[code] = fresh = Game(None, game.variant, mod=game.mod)
            game.rematch = code
            return {"code": code, "token": fresh.seat("w", user)}
        if action == "move":
            wanted = data.get("move")
            if game.mod_id:
                move = next((m for m in game.view(token)["moves"] if m == wanted), None)
            else:
                move = next((m for m in game.view(token)["moves"] if list(m) == wanted), None)
            if not move:
                raise ValueError("That move is not allowed")
            colour = game.players[token]
            before = game.pos
            if game.retry_mode:
                game.was_retry = True
                game.retry_mode = None
            game.apply(move)
            if game.coach and game.coach != "milo" and not game.over and len(game.players) == 1:
                after = game.pos
                game.advice = []
                if game.evaluator:
                    game.evaluator.stop()
                threading.Thread(target=review_turn,
                                 args=(game, before, after, move, colour == "w",
                                       len(game.history) - 1), daemon=True).start()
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
            if not game.take_back():
                raise ValueError("Nothing to take back")
            game.say(game.coach, "No problem. Take it back and try again.")
            return game.view(token)
        if action == "retry":
            if not game.coach or game.coach == "milo":
                raise ValueError("Only coaches offer a retry")
            r = game.last_review
            if (not r or r["label"] not in ("Mistake", "Blunder") or game.over
                    or len(game.players) != 1 or len(game.history) < 2
                    or len(game.history) - 1 != r["ply"] + 1):
                raise ValueError("Nothing to try again")
            if game.players[token] != ("w" if game.pos.white else "b"):
                raise ValueError("Wait for your turn")
            if not game.take_back():
                raise ValueError("Nothing to try again")
            game.retry_mode = {"best": r["best"], "label": r["label"]}
            game.say(game.coach, coaches.retry_prompt(game.coach, r["label"]))
            return game.view(token)
        if action == "reveal":
            if not game.coach or game.coach == "milo":
                raise ValueError("Only coaches reveal moves")
            if not game.retry_mode:
                raise ValueError("Nothing to reveal")
            best = game.retry_mode.get("best")
            game.retry_mode = None
            game.was_retry = True
            if best:
                text = coaches.reveal_text(game.coach, best)
                game.advice = []
                game.advice_add(best, text, game.coach)
                game.say(game.coach, text)
            return game.view(token)
        if action == "emote":
            emoji = data.get("emoji")
            if emoji not in EMOTES:
                raise ValueError("Unknown emote")
            seat = game.players[token]
            now = time.time()
            if any(e[1] == seat and now - e[3] < EMOTE_GAP for e in game.emotes):
                raise ValueError("Slow down")
            game.stamp += 1
            game.emotes.append([game.stamp, seat, emoji, now])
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
        if url.path in ("/", "/index.html"):
            try:
                self._reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._reply(500, b"index.html is missing", "text/plain; charset=utf-8")
        elif url.path in ("/builder", "/builder.html"):
            try:
                self._reply(200, PAGE_BUILDER.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._reply(404, b'{"error":"builder.html is missing"}')
        elif url.path == "/favicon.ico":
            self._reply(204, b"", "image/x-icon")
        elif url.path in ("/api/state", "/api/me", "/api/leaderboard"):
            self._api(url.path.removeprefix("/api/"),
                      {k: v[0] for k, v in parse_qs(url.query).items()})
        elif url.path == "/health":
            self._reply(200, json.dumps({"ok": True, "data": store.status()}).encode())
        elif url.path.startswith("/coach-icons/"):
            name = unquote(url.path.removeprefix("/coach-icons/"))
            path = coaches.icon_path(name)
            if not path:
                self._reply(404, b'{"error":"Not found"}')
            else:
                try:
                    self._reply(200, path.read_bytes(), coaches.ICON_TYPES[path.suffix.lower()])
                except OSError:
                    self._reply(404, b'{"error":"Not found"}')
        else:
            self._reply(404, b'{"error":"Not found"}')

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= MAX_BODY:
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
