"""Coach games: play against a coach at the coach's own elo strength.

A coach game is a normal unrated game (elo never changes). Like the chess.com Play
Coach feature, the coach talks to the player: it reacts after each player move, gives
a hint when asked, allows a take back, lets the player retry a mistake, and reviews
the game at the end. Milo is different: he never plays. He appears at random moments
in any coach game and points at the worst move the player could make.

Coach features:
- Adaptive difficulty: the coach's strength moves toward the player's own elo and
  shifts a little with the player's form (best moves make the coach tougher).
- Skill-based advice: beginners hear about king safety and basic tactics, club
  players about tactics and activity, stronger players about pawn structure.
- Tone: kind, balanced or savage words on top of the coach's own personality.
- Help: the server sends the evaluation, threat arrows and a suggested move; the
  page shows as many of them as the help level asks for.
"""
import os
import random
import threading
import time
from pathlib import Path
from urllib.parse import quote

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

# Coach pictures live in the coach-icons folder next to server.py. The picture whose
# file name holds the coach's name is used for that coach (for example
# "Uncle Jackson.png", "old-dominion.jpg", "kevin.webp", "Evil-Levy.png", "milo.png").
ICON_DIR = Path(__file__).with_name("coach-icons")
ICON_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}
ICON_WORDS = {
    "uncle": ("uncle", "jackson"),
    "olddominion": ("olddominion", "dominion", "countrymusic", "band"),
    "kevin": ("kevin",),
    "evillevy": ("evillevy", "levy", "gotham"),
    "milo": ("milo",),
}


def _alnum(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def icons():
    """Coach id -> file name in the coach-icons folder, matched by the image name."""
    found = {}
    try:
        names = sorted(os.listdir(ICON_DIR))
    except OSError:
        return found
    for name in names:
        stem, ext = os.path.splitext(name)
        if ext.lower() not in ICON_TYPES:
            continue
        key = _alnum(stem)
        if not key:
            continue
        for cid in ORDER + ["milo"]:
            if cid in found:
                continue
            if any(w in key for w in ICON_WORDS[cid]):
                found[cid] = name
                break
    return found


def icon_path(name):
    """Path to a served coach icon, or None when it is not a real icon file."""
    if not name or os.path.basename(name) != name:
        return None
    if os.path.splitext(name)[1].lower() not in ICON_TYPES:
        return None
    if not (ICON_DIR / name).is_file():
        return None
    return ICON_DIR / name


def info():
    """The coach list for the page."""
    pics = icons()
    out = []
    for cid in ORDER + ["milo"]:
        row = dict(id=cid, **{k: v for k, v in COACHES[cid].items() if k != "sloppiness"})
        row["icon"] = "/coach-icons/" + quote(pics[cid]) if cid in pics else None
        out.append(row)
    return {"coaches": out}


# --- playing strength ----------------------------------------------------------------

def strength(cid, player_elo=350, bias=0.0, adaptive=True):
    """The coach's strength for this game: a dict with depth, budget, sloppy and elo.

    With adaptive on, the strength is pulled toward the player's own elo and moves a
    little with the player's form (bias goes up when the player finds good moves).
    """
    c = COACHES[cid]
    depth, slop, elo = c["depth"], c["sloppiness"], c["elo"] or 800
    if adaptive and cid in ORDER:
        player_elo = max(100, min(2500, int(player_elo or 350)))
        target = elo + (player_elo - elo) * 0.45 + float(bias) * 35
        target = int(round(max(200, min(2400, target))))
        shift = max(-2.0, min(2.0, (target - elo) / 600.0))
        depth = max(1, min(5, round(depth + shift * 1.5)))
        slop = max(0.02, min(0.85, slop * (1 - shift * 0.45)))
        elo = target
    return {"depth": int(depth), "budget": c["budget"], "sloppy": float(slop), "elo": int(elo)}


def pick(pos, cid, player_elo=350, bias=0.0, adaptive=True):
    """Choose the coach's move at the coach's strength."""
    c = strength(cid, player_elo, bias, adaptive)
    moves = pos.legal_moves()
    if not moves:
        return None
    if RNG.random() < c["sloppy"]:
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
    """Best result for the side to move over all its legal moves, and the move.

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


def threats(pos, player_white, limit=3):
    """Arrows [attacker_sq, victim_sq] for the player's pieces the enemy can win now."""
    return [[by, sq] for sq, by in hanging(pos, player_white)][:limit]


def is_brilliant(before, after, move, best):
    """A best move that gives up material: a cheaper enemy piece can take the mover."""
    if best is None or list(move) != list(best):
        return False
    s, t, promo = move
    piece = after.board[t]
    if piece == "." or piece.lower() in "kp":
        return False
    cost = VALUES[piece.lower()]
    victim = before.board[t]
    if victim != "." and VALUES.get(victim.lower(), 0) >= cost:
        return False  # a normal winning capture, not a sacrifice
    return any(VALUES.get(after.board[a].lower(), 0) < cost
               for a in _attackers(after, t, not before.white))


# --- texts ---------------------------------------------------------------------------

LINES = {
    "uncle": {
        "start": ["Welcome to the board, kiddo. Take your time.", "Hello there! Let's play a nice game."],
        "praise": ["That's a fine move, kiddo.", "Good thinking! I like that one.", "Now that is how it's done."],
        "brilliant": ["Brilliant, kiddo! You gave a piece to win the game!", "Now that is a clever sacrifice, kiddo!"],
        "threat": ["Careful, kiddo. Your {piece} on {sq} can be taken.", "Eyes open! The {piece} on {sq} is in danger."],
        "mistake": ["Hmm, that {move} is not so good, kiddo. Try another road.", "Oh dear. {move} drops something."],
        "hint": ["Try moving the {piece} on {sq} to {to}.", "Look at the {piece} on {sq}. I would play {to}."],
        "best": ["The best move was {move}, kiddo.", "I would have played {move}, kiddo."],
        "milo": "Milo says: play {move}! Ha! Don't listen to him, kiddo.",
        "milo_short": "Milo says: play {move}! Don't listen to him!",
        "win": "Well played, kiddo! You beat old Uncle Jackson.",
        "lose": "Good game, kiddo. Try again, you'll get me.",
        "draw": "A fair draw, kiddo.",
    },
    "olddominion": {
        "start": ["Ladies and gentlemen, welcome to the show!", "Grab a guitar and a pawn. Old Dominion is live at the board!"],
        "praise": ["Whoa, that move hit the right chord!", "That's a chart topper, right there.", "Smooth like a country summer."],
        "brilliant": ["A platinum record move! That sacrifice was brilliant!", "Whoa! You gave a piece and it worked. Encore!"],
        "threat": ["Hold up! The {piece} on {sq} is out on the road with no cover.", "That {piece} on {sq} is about to get played off stage."],
        "mistake": ["Ouch, {move} went off-key.", "Somebody call the road manager, {move} lost a piece."],
        "hint": ["Cue the {piece} on {sq}. Take it to {to}!", "The next verse is {sq} to {to}. Play it!"],
        "best": ["The hit single was {move}! Cue the lights.", "The best move was {move}. Play it loud!"],
        "milo": "Milo is on stage shouting {move}. Don't listen to that song!",
        "milo_short": "Milo is shouting {move}. Don't listen to that song!",
        "win": "You out-sang the whole band. Take a bow!",
        "lose": "The band wins tonight. Thank you, Jackson Chess!",
        "draw": "A duet, ladies and gentlemen. We're even.",
    },
    "kevin": {
        "start": ["Hi. Good luck, I guess.", "Ready when you are."],
        "praise": ["Nice one.", "Yeah, that's good.", "Fine. That's a good move."],
        "brilliant": ["Whoa. That's a brilliant sacrifice.", "Okay, that was actually brilliant."],
        "threat": ["Hey, your {piece} on {sq} is hanging.", "Your {piece} on {sq} can be taken."],
        "mistake": ["Not sure about {move}. That's a mistake.", "Hmm. {move}? That loses something."],
        "hint": ["Move your {piece} on {sq} to {to}.", "Try {sq} to {to}."],
        "best": ["The best move was {move}.", "Try {move}. That was the best one."],
        "milo": "Milo says {move}. Ha. Don't do that.",
        "milo_short": "Milo says {move}. Don't do that.",
        "win": "Good game. You got me.",
        "lose": "Nice try. Maybe next time.",
        "draw": "Fair enough. A draw.",
    },
    "evillevy": {
        "start": ["Oh look, a challenger. Let's see how long you last.", "Welcome to Gotham Chess, evil edition. Hope you like losing."],
        "praise": ["Ugh. Fine. That move was actually decent.", "Okay, okay, not terrible. Don't let it go to your head."],
        "brilliant": ["Ugh. A brilliant sacrifice. I hate that I have to say it.", "Fine! Brilliant. Don't expect me to clap."],
        "threat": ["Your {piece} on {sq} is just sitting there, asking to be taken.", "Free {piece} on {sq}. Don't look at me like that, it's your fault."],
        "mistake": ["{move}?! Oh no, that's a blunder. I'll take that, thank you.", "A classic beginner move, {move}. Did you even look at the board?"],
        "hint": ["Play {sq} to {to}. Even you can see why.", "The engine says {sq} to {to}. Your clock is ticking, champ."],
        "best": ["The move was {move}. Obviously.", "The best move was {move}. Even a beginner could see it. Well, not you."],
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
    "brilliant": {"brilliant": ["Brilliant! A real sacrifice."]},
    "threat": {"threat": ["Watch out, your {piece} on {sq} can be taken."]},
    "mistake": {"mistake": ["Hmm, {move} is a {label}."]},
    "hint": {"hint": ["Try {sq} to {to}."]},
    "best": {"best": ["The best move was {move}."]},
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
    "brilliant": {"brilliant": ["Brilliant! A real sacrifice."]},
    "threat": {"threat": ["Watch out, your {piece} on {sq} can be taken."]},
    "mistake": {"mistake": ["Hmm, {move} is a {label}."]},
    "hint": {"hint": ["Try {sq} to {to}."]},
    "best": {"best": ["The best move was {move}."]},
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
    if kind in SHARED and isinstance(SHARED[kind].get(kind), list):
        return SHARED[kind][kind]
    return []


def say(cid, kind, **kw):
    pool = _pool(cid, kind)
    if not pool:
        return ""
    return RNG.choice(pool).format(**kw)


def tail(extra):
    return (" " + extra) if extra else ""


# --- skill-based advice and tone -----------------------------------------------------

TONE_NAMES = {"kind": "Kind", "balanced": "Balanced", "savage": "Savage"}

TIPS = {
    "beginner": {
        "mistake": ["Tip: before you move, check if your piece can be taken.",
                    "Tip: bring out your knights and bishops, then castle to keep your king safe."],
        "praise": ["Tip: castle early to keep your king safe.",
                   "Tip: in the opening, get your pieces out toward the centre."],
    },
    "club": {
        "mistake": ["Tip: look for captures first, then check your move for a fork or pin.",
                    "Tip: check every threat on your pieces before you pick a move."],
        "praise": ["Tip: look for forks and pins before quiet moves.",
                   "Tip: put your rooks on open files."],
    },
    "advanced": {
        "mistake": ["Tip: think about your pawn structure and the squares your pieces need.",
                    "Tip: ask which of your pieces is least active before you commit."],
        "praise": ["Tip: good piece activity. Now improve your worst-placed piece.",
                   "Tip: watch the pawn breaks in the centre."],
    },
}

TONE_TAIL = {
    "kind": {"mistake": " Don't worry, we can work on it.", "threat": " No rush, just take care of it."},
    "savage": {"mistake": " Do better.", "praise": " Don't let it go to your head.", "threat": " Wake up."},
}


def skill_level(player_elo):
    elo = player_elo or 350
    return "beginner" if elo < 600 else "club" if elo < 1000 else "advanced"


def tip(player_elo, kind):
    pool = TIPS[skill_level(player_elo)].get(kind) or []
    return RNG.choice(pool) if pool else ""


# --- what the coach says ---------------------------------------------------------------

def greeting(cid):
    pool = lines(cid, "start")
    return RNG.choice(pool) if pool else ""


def comment(cid, pos, player_white, before, move, lost, label, result_text="",
            player_elo=350, tone="balanced"):
    """The coach's reaction after the player's move.

    pos is the position right after the player's move, before the coach replies.
    """
    move_text = _sq(move[0]) + " to " + _sq(move[1])
    victim = None
    found = hanging(pos, player_white)
    if found:
        victim, attacker = found[0]
    extra = tail(result_text)
    if label == "Brilliant":
        text = say(cid, "brilliant") + " (Brilliant)"
        t = tip(player_elo, "praise")
        if t:
            text += " " + t
        return "praise", text + extra
    if label in ("Blunder", "Mistake", "Inaccuracy") or lost >= 60:
        sq = victim if victim is not None else move[1]
        text = say(cid, "mistake", move=move_text, piece=piece_name(pos.board, sq),
                   sq=_sq(sq), label=label or "Inaccuracy")
        if label:
            text += " (" + label + ")"
        t = tip(player_elo, "mistake")
        if t:
            text += " " + t
        text += TONE_TAIL.get(tone, {}).get("mistake", "")
        return "mistake", text + extra
    if victim is not None:
        text = say(cid, "threat", piece=piece_name(pos.board, victim), sq=_sq(victim))
        text += TONE_TAIL.get(tone, {}).get("threat", "")
        return "threat", text + extra
    if label in ("Best", "Good"):
        text = say(cid, "praise")
        text += " (Best move)" if label == "Best" else " (Good move)"
        if label == "Best" and RNG.random() < 0.5:
            t = tip(player_elo, "praise")
            if t:
                text += " " + t
        if label == "Best":
            text += TONE_TAIL.get(tone, {}).get("praise", "")
        return "praise", text + extra
    return "praise" if label else "", (say(cid, "praise") if label else "") + extra


def piece_name(board, sq):
    return PIECES.get(board[sq].lower(), "piece")


def hint_text(cid, board, move):
    """What the coach says for a suggested move, given the board before the move."""
    return say(cid, "hint", piece=piece_name(board, move[0]), sq=_sq(move[0]), to=_sq(move[1]))


def reveal_text(cid, move):
    """The coach shows the best move after a retry."""
    return say(cid, "best", move=_sq(move[0]) + " to " + _sq(move[1]))


def hint(pos):
    """A move suggestion for the side to move, or None."""
    score, move = evaluate(pos)
    if not move:
        return None
    return {"move": list(move), "score": score}


def classification(mv, best, loss, brilliant=False):
    """chess.com style label for a move that lost `loss` centipawns from the best move."""
    if brilliant:
        return "Brilliant"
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


LABELS = ("Brilliant", "Best", "Good", "Inaccuracy", "Mistake", "Blunder")

RETRY = {
    "uncle": ["That was a {label}, kiddo. Take it back and look for a better move.",
              "No rush, kiddo. That was a {label}. Try to find a better move."],
    "olddominion": ["Ouch, a {label}. Rewind the tape and play a better move!",
                    "That was a {label}. Take it from the top and find a better move."],
    "kevin": ["That was a {label}. Try again and find a better move.",
              "Take it back. Try to find a better move than that {label}."],
    "evillevy": ["A {label}. Shocking. Take it back and try to find a better move.",
                 "That was a {label}, champ. Take it back and look again."],
}
RETRY_SHARED = ["That was a {label}. Try to find a better move on the board."]

RETRY_OK = {
    "uncle": ["Yes! That is much better, kiddo.", "That's the move, kiddo. Well done!"],
    "olddominion": ["Now that's a hit! Much better.", "Yes! That's the right chord."],
    "kevin": ["Yes. That's better.", "Good. That's the move."],
    "evillevy": ["Fine. That's better. Don't get used to it.", "Yes, that's the move. Took you long enough."],
}


def retry_prompt(cid, label):
    pool = RETRY.get(cid) or RETRY_SHARED
    return RNG.choice(pool).format(label=label)


def retry_ok(cid):
    pool = RETRY_OK.get(cid) or ["Yes! That's much better."]
    return RNG.choice(pool)


def review_summary(cid, review):
    """A short post-game review: the move labels and the worst moment."""
    counts = {k: 0 for k in LABELS}
    for r in review:
        lab = r.get("label")
        if lab in counts:
            counts[lab] += 1
    total = len(review)
    if not total:
        return {"counts": counts, "text": "No moves to review this time."}
    bits = [f"{counts[k]} {k}" for k in LABELS if counts[k]]
    text = "Your moves: " + ", ".join(bits) + "."
    bad = [r for r in review if r.get("label") in ("Mistake", "Blunder")]
    if bad:
        worst = max(bad, key=lambda r: r.get("lost", 0))
        mv = worst.get("move") or [0, 0]
        text += f" The worst was {_sq(mv[0])} to {_sq(mv[1])} ({worst['label']})."
    good = counts["Brilliant"] + counts["Best"]
    if good:
        text += f" You found the best move {good} time" + ("s" if good > 1 else "") + "."
    elif counts["Blunder"] == 0 and counts["Mistake"] == 0:
        text += " No mistakes. Solid game."
    return {"counts": counts, "text": text}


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


# --- emote reactions -----------------------------------------------------------------

# What each coach sends back when the player uses an emote in a coach game.
EMOTE_REACTIONS = {
    "uncle": {"default": ["👍", "👋"], "😡": ["😢"], "😂": ["👍"], "😮": ["😮"], "😢": ["👍"], "👍": ["👍"], "👋": ["👋"]},
    "olddominion": {"default": ["👋", "👍"], "😡": ["😮"], "😂": ["😂", "👍"], "😮": ["😮"], "😢": ["👍"], "👍": ["👍", "👋"], "👋": ["👋"]},
    "kevin": {"default": ["👍"], "😡": ["😮"], "😂": ["👍"], "😮": ["😮"], "😢": ["👍"], "👍": ["👍"], "👋": ["👋"]},
    "evillevy": {"default": ["😂"], "😡": ["😂"], "😂": ["😡"], "😮": ["😂"], "😢": ["😂"], "👍": ["😂"], "👋": ["😂"]},
}


def emote_reply(cid, emoji):
    """The coach's emote answer to the player's emote."""
    table = EMOTE_REACTIONS.get(cid) or EMOTE_REACTIONS["kevin"]
    pool = table.get(emoji) or table["default"]
    return RNG.choice(pool)


# --- background review ----------------------------------------------------------------

def _game_lock():
    """The server's game lock, so a finished review cannot slip in while a move is applied."""
    import server
    return server.lock


class Evaluator:
    """Runs the slow review of the player's last move in the background."""

    def __init__(self, game):
        self.game = game
        self.lock = threading.Lock()
        self.before = None
        self.after = None
        self.move = None
        self.player_white = True
        self.ply = 0
        self.token = 0

    def start(self, before, after, move, player_white, ply=0):
        with self.lock:
            self.token += 1
            token = self.token
        self.before, self.after, self.move = before, after, move
        self.player_white = player_white
        self.ply = ply
        threading.Thread(target=self._run, args=(token,), daemon=True).start()

    def stop(self):
        with self.lock:
            self.token += 1
            self.before = self.after = self.move = None

    def _run(self, token):
        before, after, move, ply = self.before, self.after, self.move, self.ply
        if before is None or after is None or move is None:
            return
        lost, best = gain(before, after, move)
        brilliant = is_brilliant(before, after, move, best)
        label = classification(move, best, lost, brilliant)
        with self.lock:
            if token != self.token:
                return
        with _game_lock():
            if token == self.token:
                self.game.pending = (before, after, self.player_white, list(move), lost,
                                     label, list(best) if best else None, ply)
        self.before = self.after = self.move = None
