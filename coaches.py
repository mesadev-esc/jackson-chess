"""Coach games: play against a coach at the coach's own elo strength.

A coach game is a normal unrated game (elo never changes). Like the chess.com Play
Coach feature, the coach talks to the player: it reacts after each player move, gives
a hint when asked, allows a take back, and gives a small review at the end. Milo is
different: he never plays. He appears at random moments in any coach game and points
at the worst move the player could make.
"""
import random
import threading
import time

import ai
import rules

PIECES = {"k": "king", "q": "queen", "r": "rook", "b": "bishop", "n": "knight",
          "p": "pawn", "j": "Jackson"}
VALUES = ai.VALUES
MATE = ai.MATE
RNG = random.Random()

# Strength: how many half moves the engine looks ahead, how long it may think (seconds),
# and how often it picks a non-best move (0 never, 1 always random).
COACHES = {
    "uncle": {
        "name": "Uncle Jackson",
        "title": "The original Jackson Chess coach",
        "elo": 350, "depth": 2, "budget": 0.4, "sloppiness": 0.7,
        "style": "Kind and a little old-fashioned. Calls you 'kiddo'.",
    },
    "olddominion": {
        "name": "Old Dominion",
        "title": "The Amazing Fabulous Country Music Band",
        "elo": 600, "depth": 3, "budget": 0.8, "sloppiness": 0.45,
        "style": "Talks about the band, songs and the road between moves.",
    },
    "kevin": {
        "name": "Kevin",
        "title": "Just Kevin",
        "elo": 800, "depth": 4, "budget": 1.2, "sloppiness": 0.3,
        "style": "An ordinary guy. Short, simple advice.",
    },
    "evillevy": {
        "name": "Evil Levy",
        "title": "Gotham Chess, but evil",
        "elo": 1300, "depth": 5, "budget": 2.0, "sloppiness": 0.08,
        "style": "Loud, sarcastic and ruthless. Loves to point at your blunders.",
    },
    "milo": {
        "name": "Milo",
        "title": "Shows up at random and tells you the worst move",
        "elo": None, "depth": 1, "budget": 0.2, "sloppiness": 1.0,
        "style": "Never plays. Appears now and then in any coach game.",
    },
}
ORDER = ["uncle", "olddominion", "kevin", "evillevy"]


def info():
    """The coach list for the page."""
    return {"coaches": [dict(id=cid, **{k: v for k, v in COACHES[cid].items() if k != "sloppiness"})
                        for cid in ORDER + ["milo"]]}


# --- playing strength ----------------------------------------------------------------

def pick(pos, cid):
    """Choose the coach's move at the coach's strength."""
    c = COACHES[cid]
    moves = pos.legal_moves()
    if not moves:
        return None
    if RNG.random() < c["sloppiness"]:
        return RNG.choice(moves)
    best = _best_move(pos, moves, c["depth"], c["budget"])
    return best or RNG.choice(moves)


def _best_move(pos, moves, depth, budget):
    """A fixed-depth search. Returns the best move, or None when time runs out."""
    deadline = time.monotonic() + budget
    try:
        alpha, leader = -MATE * 2, moves[0]
        for m in ai._order(pos, moves):
            score = -ai._search(pos.make(m), depth - 1, -MATE * 2, -alpha, deadline, 1)
            if score > alpha:
                alpha, leader = score, m
        return leader
    except ai._Timeout:
        return None


def _evaluate_and_best(pos, seconds=0.6):
    """Best result for the side to move over all its legal moves, and that move.

    The search is fixed at depth 2 and the fine score of a finished search is never
    mixed with the rough score of one cut short by the clock.
    """
    moves = pos.legal_moves()
    if not moves:
        return (-MATE if pos.in_check() else 0), None
    best, leader, deadline, started = -MATE * 2, moves[0], time.monotonic() + seconds, False
    try:
        for m in ai._order(pos, moves):
            score = -ai._search(pos.make(m), 2, -MATE * 2, -best, deadline, 1)
            started = True
            if score > best:
                best, leader = score, m
    except ai._Timeout:
        if not started:
            return ai._evaluate(pos), leader
    return best, leader


def evaluate(pos):
    """Quick opinion of a position from the side to move: (score, best_move).

    Positive is good for the side to move. A forced mate is about +MATE.
    """
    return _evaluate_and_best(pos)


def _evaluate_and_best(pos, seconds=0.6):
    """Best result for the side to move over all its legal moves, and the move."""
    moves = pos.legal_moves()
    if not moves:
        return (-MATE if pos.in_check() else 0), None
    best, leader, deadline, started = -MATE * 2, moves[0], time.monotonic() + seconds, False
    try:
        for m in ai._order(pos, moves):
            score = -ai._search(pos.make(m), 2, -MATE * 2, -best, deadline, 1)
            started = True
            if score > best:
                best, leader = score, m
    except ai._Timeout:
        if not started:
            return ai._evaluate(pos), leader
    return best, leader


def _score(pos, seconds=0.6):
    """Best result for the side to move over all its moves, fixed depth 2."""
    return _evaluate_and_best(pos, seconds)[0]


def gain(before, after, move):
    """Centipawns the side to move loses by playing `move` instead of its best move.

    before is the position before the move, after the position after it. Returns
    (lost, best). lost is 0 for the best move and bigger for worse moves.
    """
    was, best = _evaluate_and_best(before)
    if not best:
        return 0, None
    if list(move) == list(best):
        return 0, best
    now = -_score(after)
    if was > MATE // 2 and now > MATE // 2:
        return 0, best
    return max(0, was - now), best


def worst_move(pos):
    """Milo's idea: the legal move that leaves the side to move in the worst shape."""
    moves = pos.legal_moves()
    if not moves:
        return None
    moves = ai._order(pos, moves)
    moves.reverse()  # try quiet moves first
    deadline = time.monotonic() + 0.4
    worst, loser = MATE * 2, moves[0]
    for m in moves[:20]:
        if time.monotonic() > deadline:
            break
        try:
            score = -ai._search(pos.make(m), 1, -MATE * 2, MATE * 2, deadline, 1)
        except ai._Timeout:
            break
        if score < worst:
            worst, loser = score, m
    return loser


# --- small helpers -------------------------------------------------------------------

def _sq(sq):
    return rules.name(sq)


def _attackers(pos, target, by_white):
    """Squares of the side by_white whose attacks reach target."""
    b = pos.board
    out = []
    f = target % 8
    step = 8 if by_white else -8
    back = target + step
    if 0 <= back < 64:
        pawn = "P" if by_white else "p"
        if f > 0 and b[back - 1] == pawn:
            out.append(back - 1)
        if f < 7 and b[back + 1] == pawn:
            out.append(back + 1)
    knight = "N" if by_white else "n"
    out += [s for s in rules.KNIGHTS[target] if b[s] == knight]
    king = "K" if by_white else "k"
    out += [s for s in rules.KINGS[target] if b[s] == king]
    for dirs, kinds in ((rules.ORTH, "r" + "q" + "j"), (rules.DIAG, "b" + "q" + "j")):
        kinds = kinds.upper() if by_white else kinds
        for d in dirs:
            for s in rules.RAYS[d][target]:
                if b[s] != ".":
                    if b[s] in kinds:
                        out.append(s)
                    break
    return out


def hanging(pos, white):
    """The side `white`'s pieces that the enemy can win right now, dearest first.

    Returns [(victim_sq, attacker_sq)]. A capture counts when the attacker costs less
    than the victim (or the same), so a simple bad trade does not count.
    """
    b = pos.board
    out = []
    for sq, p in enumerate(b):
        if p == "." or p.isupper() != white or p.lower() == "k":
            continue
        victim = VALUES[p.lower()]
        cheapest = None
        for s in _attackers(pos, sq, not white):
            cost = VALUES.get(b[s].lower(), 0)
            if cheapest is None or cost < cheapest:
                cheapest = cost
        if cheapest is not None and victim > cheapest:
            out.append((victim, sq, _attackers(pos, sq, not white)[0]))
    out.sort(reverse=True)
    return [(sq, by) for _, sq, by in out]


# --- texts ---------------------------------------------------------------------------

LINES = {
    "uncle": {
        "start": ["Welcome to the board, kiddo. Take your time.", "Hello there! Let's play a nice game."],
        "praise": ["That's a fine move, kiddo.", "Good thinking! I like that one.", "Now that is how it's done."],
        "threat": ["Careful, kiddo. Your {piece} on {sq} can be taken.", "Eyes open! The {piece} on {sq} is in danger."],
        "mistake": ["Hmm, that {move} is not so good, kiddo. Try another road.", "Oh dear. {move} drops something."],
        "hint": ["Try moving the {piece} on {sq} to {to}.", "Look at the {piece} on {sq}. I would play {to}."],
        "milo": "Milo says: play {move}! Ha! Don't listen to him, kiddo.",
        "milo_short": "Milo says: play {move}! Don't listen to him!",
        "win": "Well played, kiddo! You beat old Uncle Jackson.",
        "lose": "Good game, kiddo. Try again, you'll get me.",
        "draw": "A fair draw, kiddo.",
    },
    "olddominion": {
        "start": ["Ladies and gentlemen, welcome to the show!", "Grab a guitar and a pawn. Old Dominion is live at the board!"],
        "praise": ["Whoa, that move hit the right chord!", "That's a chart topper, right there.", "Smooth like a country summer."],
        "threat": ["Hold up! The {piece} on {sq} is out on the road with no cover.", "That {piece} on {sq} is about to get played off stage."],
        "mistake": ["Ouch, {move} went off-key.", "Somebody call the road manager, {move} lost a piece."],
        "hint": ["Cue the {piece} on {sq}. Take it to {to}!", "The next verse is {sq} to {to}. Play it!"],
        "milo": "Milo is on stage shouting {move}. Don't listen to that song!",
        "milo_short": "Milo is shouting {move}. Don't listen to that song!",
        "win": "You out-sang the whole band. Take a bow!",
        "lose": "The band wins tonight. Thank you, Jackson Chess!",
        "draw": "A duet, ladies and gentlemen. We're even.",
    },
    "kevin": {
        "start": ["Hi. Good luck, I guess.", "Ready when you are."],
        "praise": ["Nice one.", "Yeah, that's good.", "Fine. That's a good move."],
        "threat": ["Hey, your {piece} on {sq} is hanging.", "Your {piece} on {sq} can be taken."],
        "mistake": ["Not sure about {move}. That's a mistake.", "Hmm. {move}? That loses something."],
        "hint": ["Move your {piece} on {sq} to {to}.", "Try {sq} to {to}."],
        "milo": "Milo says {move}. Ha. Don't do that.",
        "milo_short": "Milo says {move}. Don't do that.",
        "win": "Good game. You got me.",
        "lose": "Nice try. Maybe next time.",
        "draw": "Fair enough. A draw.",
    },
    "evillevy": {
        "start": ["Oh look, a challenger. Let's see how long you last.", "Welcome to Gotham Chess, evil edition. Hope you like losing."],
        "praise": ["Ugh. Fine. That move was actually decent.", "Okay, okay, not terrible. Don't let it go to your head."],
        "threat": ["Your {piece} on {sq} is just sitting there, asking to be taken.", "Free {piece} on {sq}. Don't look at me like that, it's your fault."],
        "mistake": ["{move}?! Oh no, that's a blunder. I'll take that, thank you.", "A classic beginner move, {move}. Did you even look at the board?"],
        "hint": ["Play {sq} to {to}. Even you can see why.", "The engine says {sq} to {to}. Your clock is ticking, champ."],
        "milo": "Milo suggests {move}. He's not even your coach, and he's funnier than you.",
        "milo_short": "Milo suggests {move}. He's not even your coach.",
        "win": "Lucky. Absolutely lucky. Rematch.",
        "lose": "You lose to Evil Levy. Not a surprise, but here we are.",
        "draw": "A draw? That's the worst ending of all.",
    },
    "milo": {
        "win": "Milo here. You won. Whatever.",
        "lose": "Milo here. You lost. Should've listened to me.",
        "draw": "Milo here. A draw. Boring.",
    },
    "start": {"start": ["Good luck!"]},
    "praise": {"praise": ["Nice move."]},
    "threat": {"threat": ["Watch out, your {piece} on {sq} can be taken."]},
    "mistake": {"mistake": ["Hmm, {move} is a {label}."]},
    "hint": {"hint": ["Try {sq} to {to}."]},
    "milo": {"milo": ["Milo says: play {move}! Don't listen to him."],
             "milo_short": ["Milo says: play {move}!"]},
    "end": {
        "win": ["Good work, {name}.", "You won against {name}. Nice game."],
        "lose": ["Good try, {name}.", "You lost to {name}. Try again."],
        "draw": ["A draw against {name}.", "Even game against {name}."],
    },
}


def lines(cid, kind):
    return LINES.get(cid, {}).get(kind) or LINES["end"].get(kind) or []


# One-line pools used across all coaches: kind -> pool. Kinds that exist in a coach's
# own LINES (or as an outcome such as "win") use that coach's words first.
SHARED = {
    "end": {"win": ["Good work, {name}.", "You won against {name}. Nice game."],
            "lose": ["Good try, {name}.", "You lost to {name}. Try again."],
            "draw": ["A draw against {name}.", "Even game against {name}."]},
    "start": {"start": ["Good luck!"]},
    "praise": {"praise": ["Nice move."]},
    "threat": {"threat": ["Watch out, your {piece} on {sq} can be taken."]},
    "mistake": {"mistake": ["Hmm, {move} is a {label}."]},
    "hint": {"hint": ["Try {sq} to {to}."]},
    "milo_short": {"milo_short": ["Milo says: play {move}!"]},
}


def _pool(cid, kind, outcome=None):
    """The list of lines for a coach and a kind, falling back to the shared lines."""
    own = LINES.get(cid, {})
    if outcome is not None:
        if isinstance(own.get(outcome), list):
            return own[outcome]
        return SHARED["end"][outcome]
    if isinstance(own.get(kind), list):
        return own[kind]
    if kind == "milo":
        return _pool(cid, "milo_short")
    for family in SHARED:
        if kind == family or kind in SHARED[family]:
            if kind in SHARED[family]:
                return SHARED[kind][kind]
    return []


def say(cid, kind, **kw):
    pool = _pool(cid, kind)
    if not pool:
        return ""
    return RNG.choice(pool).format(**kw)


def tail(extra):
    return (" " + extra) if extra else ""


# --- what the coach says ---------------------------------------------------------------

def greeting(cid):
    pool = lines(cid, "start")
    return RNG.choice(pool) if pool else ""


def comment(cid, pos, player_white, before, move, lost, label, result_text=""):
    """The coach's reaction after the player's move. pos is the position after the move."""
    move_text = _sq(move[0]) + " to " + _sq(move[1])
    victim = None
    found = hanging(pos, not player_white)
    if found:
        victim, attacker = found[0]
    if label in ("Blunder", "Mistake", "Inaccuracy") or lost >= 60:
        piece = piece_name(pos.board, victim if victim is not None else move[1])
        sq = _sq(victim if victim is not None else move[1])
        text = say(cid, "mistake", move=move_text, piece=piece, sq=sq, label=label)
        if label:
            text += " (" + label + ")"
        return "mistake", text + tail(result_text)
    if victim is not None:
        return "threat", say(cid, "threat", piece=piece_name(pos.board, victim), sq=_sq(victim)) + tail(result_text)
    if label in ("Best", "Good"):
        text = say(cid, "praise")
        if label == "Best":
            text += " (Best move)"
        return "praise", text + tail(result_text)
    return "praise" if label else "", (say(cid, "praise") if label else "") + tail(result_text)


def piece_name(board, sq):
    return PIECES.get(board[sq].lower(), "piece")


def hint_text(cid, board, move):
    """What the coach says for a suggested move, given the board before the move."""
    return say(cid, "hint", piece=piece_name(board, move[0]), sq=_sq(move[0]), to=_sq(move[1]))


def hint(pos):
    """A move suggestion for the side to move, or None."""
    score, move = evaluate(pos)
    if not move:
        return None
    return {"move": list(move), "score": score}


def classification(mv, best, loss):
    """chess.com style label for a move that lost `loss` centipawns from the best move."""
    if best is not None and list(mv) == list(best):
        return "Best"
    if loss >= 300:
        return "Blunder"
    if loss >= 150:
        return "Mistake"
    if loss >= 60:
        return "Inaccuracy"
    if loss <= 10:
        return "Best"
    return "Good"


def milo_move(pos, cid, ply, chance=0.2):
    """Decide if Milo shows up now. Returns (move, text) or (None, '')."""
    if cid == "milo" or ply < 2 or RNG.random() > chance:
        return None, ""
    move = worst_move(pos)
    if not move:
        return None, ""
    text = ""
    if cid in COACHES and cid != "milo":
        text = say(cid, "milo", move=_sq(move[0]) + " to " + _sq(move[1]))
    if not text:
        text = say(cid, "milo_short", move=_sq(move[0]) + " to " + _sq(move[1]))
    return list(move), text


def end_line(cid, outcome, result_text=""):
    """The coach's word at the end of the game. outcome is win, lose or draw."""
    name = COACHES[cid]["name"] if cid in COACHES else "the coach"
    return RNG.choice(_pool(cid, "", outcome)).format(name=name) + tail(result_text)


def _game_lock():
    """The server's game lock, so a finished review cannot slip in while a move is applied."""
    import server
    return server.lock


class Evaluator:
    """Runs the slow review of the player's last move in the background."""

    def __init__(self, game):
        self.game = game
        self.lock = threading.Lock()
        self.pos = None
        self.before = None
        self.move = None
        self.player_white = True
        self.token = 0

    def start(self, before, after, move, player_white):
        with self.lock:
            self.token += 1
            token = self.token
        self.before, self.after, self.move = before, after, move
        self.player_white = player_white
        threading.Thread(target=self._run, args=(token,), daemon=True).start()

    def stop(self):
        with self.lock:
            self.token += 1
            self.before = self.after = self.move = None

    def _run(self, token):
        before, after, move = self.before, self.after, self.move
        if before is None or after is None or move is None:
            return
        lost, best = gain(before, after, move)
        label = classification(move, best, lost)
        with self.lock:
            if token != self.token:
                return
        with _game_lock():
            if token == self.token:
                self.game.pending = (before, after, self.player_white, move, lost, label)
        self.before = self.after = self.move = None
