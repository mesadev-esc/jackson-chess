"""Jackson Chess rules. Square 0 is a8, square 63 is h1. Uppercase is White."""

START = list("rjbqkbnr" "pppppppp" + "." * 32 + "PPPPPPPP" "RJBQKBNR")
STANDARD = list("rnbqkbnr" "pppppppp" + "." * 32 + "PPPPPPPP" "RNBQKBNR")

VARIANTS = {"jackson": "Jackson chess", "standard": "Standard chess"}


def start_board(variant="jackson"):
    """The opening board of a game mode."""
    if variant == "standard":
        return list(STANDARD)
    if variant == "jackson":
        return list(START)
    raise ValueError("Unknown game mode")

ORTH = ((1, 0), (-1, 0), (0, 1), (0, -1))
DIAG = ((1, 1), (1, -1), (-1, 1), (-1, -1))
KNIGHT = ((1, 2), (2, 1), (-1, 2), (-2, 1), (1, -2), (2, -1), (-1, -2), (-2, -1))


def _ray(sq, df, dr):
    f, r = sq % 8 + df, sq // 8 + dr
    while 0 <= f < 8 and 0 <= r < 8:
        yield r * 8 + f
        f, r = f + df, r + dr


RAYS = {d: [tuple(_ray(s, *d)) for s in range(64)] for d in ORTH + DIAG}
KNIGHTS = [tuple(t[0] for d in KNIGHT if (t := tuple(_ray(s, *d)))) for s in range(64)]
KINGS = [tuple(RAYS[d][s][0] for d in ORTH + DIAG if RAYS[d][s]) for s in range(64)]
CORNERS = {63: "K", 56: "Q", 7: "k", 0: "q"}


def name(sq):
    return "abcdefgh"[sq % 8] + str(8 - sq // 8)


class Position:
    def __init__(self, board=None, white=True, castling="KQkq", ep=None, halfmove=0, fullmove=1):
        self.board = list(board or START)
        self.white, self.castling, self.ep = white, castling, ep
        self.halfmove, self.fullmove = halfmove, fullmove

    def attacked(self, sq, by_white):
        b = self.board
        own = str.upper if by_white else str.lower
        f = sq % 8
        pr = sq + (8 if by_white else -8)
        if 0 <= pr < 64:
            if f > 0 and b[pr - 1] == own("p"):
                return True
            if f < 7 and b[pr + 1] == own("p"):
                return True
        if any(b[t] == own("n") for t in KNIGHTS[sq]):
            return True
        if any(b[t] == own("k") for t in KINGS[sq]):
            return True
        for dirs, kinds in ((ORTH, own("r") + own("q") + own("j")),
                            (DIAG, own("b") + own("q") + own("j"))):
            for d in dirs:
                for t in RAYS[d][sq]:
                    if b[t] != ".":
                        if b[t] in kinds:
                            return True
                        break
        return False

    def in_check(self, white=None):
        white = self.white if white is None else white
        return self.attacked(self.board.index("K" if white else "k"), not white)

    def _pseudo(self):
        b, white = self.board, self.white
        mine = str.isupper if white else str.islower
        theirs = str.islower if white else str.isupper
        for s, p in enumerate(b):
            if p == "." or not mine(p):
                continue
            kind = p.lower()
            if kind == "p":
                step = -8 if white else 8
                start, last = (6, 0) if white else (1, 7)
                one = s + step
                if not 0 <= one < 64:
                    continue
                targets = []
                if b[one] == ".":
                    targets.append(one)
                    if s // 8 == start and b[one + step] == ".":
                        targets.append(one + step)
                for df in (-1, 1):
                    if 0 <= s % 8 + df < 8:
                        t = one + df
                        if (b[t] != "." and theirs(b[t])) or t == self.ep:
                            targets.append(t)
                for t in targets:
                    if t // 8 == last:
                        for promo in "qrbn":
                            yield s, t, promo
                    else:
                        yield s, t, ""
            elif kind in "nk":
                for t in (KNIGHTS if kind == "n" else KINGS)[s]:
                    if b[t] == "." or theirs(b[t]):
                        yield s, t, ""
                if kind == "k":
                    yield from self._castles(s)
            else:
                dirs = ORTH if kind == "r" else DIAG if kind == "b" else ORTH + DIAG
                for d in dirs:
                    for t in RAYS[d][s]:
                        if b[t] == ".":
                            if kind != "j":
                                yield s, t, ""
                            continue
                        if theirs(b[t]):
                            yield s, t, ""
                        break
                if kind == "j":
                    for t in range(64):
                        if b[t] == ".":
                            yield s, t, ""

    def _castles(self, s):
        home = 60 if self.white else 4
        if s != home or self.attacked(s, not self.white):
            return
        b, rook = self.board, "R" if self.white else "r"
        for flag, rook_sq, empty, path in (("K", home + 3, (1, 2), (1, 2)),
                                           ("Q", home - 4, (-1, -2, -3), (-1, -2))):
            flag = flag if self.white else flag.lower()
            if (flag in self.castling and b[rook_sq] == rook
                    and all(b[home + o] == "." for o in empty)
                    and not any(self.attacked(home + o, not self.white) for o in path)):
                yield s, home + path[-1], ""

    def make(self, move):
        s, t, promo = move
        b = self.board[:]
        p, captured = b[s], b[t]
        b[s], b[t] = ".", p
        ep = None
        if p.lower() == "p":
            if t == self.ep:
                b[t + (8 if self.white else -8)] = "."
            if abs(t - s) == 16:
                ep = (s + t) // 2
            if promo:
                b[t] = promo.upper() if self.white else promo
        if p.lower() == "k" and abs(t - s) == 2:
            rs, rt = (s + 3, s + 1) if t > s else (s - 4, s - 1)
            b[rt], b[rs] = b[rs], "."
        rights = self.castling
        if p.lower() == "k":
            for flag in ("KQ" if self.white else "kq"):
                rights = rights.replace(flag, "")
        for sq in (s, t):
            if sq in CORNERS:
                rights = rights.replace(CORNERS[sq], "")
        reset = p.lower() == "p" or captured != "."
        return Position(b, not self.white, rights, ep,
                        0 if reset else self.halfmove + 1,
                        self.fullmove + (0 if self.white else 1))

    def legal_moves(self):
        out = []
        for m in self._pseudo():
            if not self.make(m).in_check(self.white):
                out.append(m)
        return out

    def key(self):
        return "".join(self.board), self.white, self.castling, self.ep

    def has_jackson(self):
        return "j" in self.board or "J" in self.board

    def fen(self):
        rows = []
        for r in range(8):
            row, gap = "", 0
            for p in self.board[r * 8:r * 8 + 8]:
                if p == ".":
                    gap += 1
                else:
                    row += (str(gap) if gap else "") + p
                    gap = 0
            rows.append(row + (str(gap) if gap else ""))
        ep = name(self.ep) if self.ep is not None else "-"
        return (f"{'/'.join(rows)} {'w' if self.white else 'b'} {self.castling or '-'} "
                f"{ep} {self.halfmove} {self.fullmove}")


def result(pos, history):
    if not pos.legal_moves():
        if pos.in_check():
            return f"Checkmate. {'Black' if pos.white else 'White'} wins."
        return "Draw by stalemate."
    if pos.halfmove >= 100:
        return "Draw by the 50-move rule."
    if history.count(pos.key()) >= 3:
        return "Draw by repetition."
    if getattr(pos, "custom", False):
        return None  # custom modes can have any pieces, so the chess material rule is not used
    rest = sorted(p.lower() for p in pos.board if p not in ".Kk")
    if rest in ([], ["b"], ["n"]):
        return "Draw: not enough material to mate."
    return None
