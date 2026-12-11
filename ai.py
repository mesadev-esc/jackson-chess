"""Computer opponent: Stockfish for standard positions, own search while a Jackson lives."""
import os
import random
import shutil
import subprocess
import threading
import time

from rules import name

VALUES = {"p": 100, "n": 320, "b": 330, "r": 500, "q": 900, "j": 1100, "k": 0}
MATE = 100_000


class Stockfish:
    def __init__(self):
        local = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "stockfish.exe" if os.name == "nt" else "stockfish")
        self.path = (os.environ.get("STOCKFISH_PATH")
                     or (local if os.path.isfile(local) else None)
                     or shutil.which("stockfish"))
        self.proc = None
        self.lock = threading.Lock()

    def _send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def _wait(self, prefix):
        while line := self.proc.stdout.readline():
            if line.startswith(prefix):
                return line.split()
        raise OSError("Stockfish stopped responding")

    def best(self, fen, skill, ms):
        if not self.path:
            return None
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.proc = subprocess.Popen([self.path], stdin=subprocess.PIPE,
                                                 stdout=subprocess.PIPE, text=True)
                    self._send("uci")
                    self._wait("uciok")
                self._send(f"setoption name Skill Level value {skill}")
                self._send(f"position fen {fen}")
                self._send(f"go movetime {ms}")
                return self._wait("bestmove")[1]
            except (OSError, IndexError) as e:
                print("Stockfish error:", e)
                self.proc = None
                return None


stockfish = Stockfish()


class _Timeout(Exception):
    pass


def _evaluate(pos):
    score = 0
    for sq, p in enumerate(pos.board):
        if p == ".":
            continue
        kind = p.lower()
        v = VALUES[kind]
        centre = 6 - (abs(sq % 8 - 3.5) + abs(sq // 8 - 3.5))
        if kind in "nbp":
            v += centre * 6
        if kind == "p":
            v += (6 - sq // 8 if p.isupper() else sq // 8 - 1) * 5
        score += v if p.isupper() else -v
    return score if pos.white else -score


def _order(pos, moves):
    def key(m):
        victim = pos.board[m[1]]
        if victim == ".":
            return 0
        return 10 * VALUES[victim.lower()] - VALUES[pos.board[m[0]].lower()] + 10_000
    return sorted(moves, key=key, reverse=True)


def _quiet(pos, alpha, beta, deadline, depth=4):
    if time.monotonic() > deadline:
        raise _Timeout
    stand = _evaluate(pos)
    if stand >= beta or depth == 0:
        return stand
    alpha = max(alpha, stand)
    for m in _order(pos, [m for m in pos._pseudo() if pos.board[m[1]] != "."]):
        child = pos.make(m)
        if child.in_check(pos.white):
            continue
        score = -_quiet(child, -beta, -alpha, deadline, depth - 1)
        if score >= beta:
            return score
        alpha = max(alpha, score)
    return alpha


def _search(pos, depth, alpha, beta, deadline, ply):
    if depth == 0:
        return _quiet(pos, alpha, beta, deadline)
    found = False
    for m in _order(pos, pos._pseudo()):
        if time.monotonic() > deadline:
            raise _Timeout
        child = pos.make(m)
        if child.in_check(pos.white):
            continue
        found = True
        score = -_search(child, depth - 1, -beta, -alpha, deadline, ply + 1)
        if score >= beta:
            return score
        alpha = max(alpha, score)
    if not found:
        return -MATE + ply if pos.in_check() else 0
    return alpha


def _own_search(pos, seconds):
    moves = pos.legal_moves()
    random.shuffle(moves)
    moves = _order(pos, moves)
    best = moves[0]
    deadline = time.monotonic() + seconds
    try:
        for depth in range(1, 6):
            alpha, leader = -MATE * 2, best
            for m in [best] + [m for m in moves if m != best]:
                score = -_search(pos.make(m), depth - 1, -MATE * 2, -alpha, deadline, 1)
                if score > alpha:
                    alpha, leader = score, m
                    if depth > 1:
                        best = leader
            best = leader
    except _Timeout:
        pass
    return best


def choose(pos, level):
    """Return (move, engine_name). level is 'easy', 'medium' or 'hard'."""
    skill, ms, seconds = {"easy": (1, 200, 0.5), "medium": (8, 600, 2),
                          "hard": (20, 1500, 6)}[level]
    if not pos.has_jackson():
        uci = stockfish.best(pos.fen(), skill, ms)
        for m in pos.legal_moves():
            if uci == name(m[0]) + name(m[1]) + m[2]:
                return m, "Stockfish"
    return _own_search(pos, seconds), "Jackson engine"
