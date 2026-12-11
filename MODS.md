# Mod system plan

This is the plan only. No mod code is in the game yet. The aim is a mod builder:
players make a piece, give it moves and attack rules, and play it without
writing code.

## Why the current rules need a step first

`rules.py` knows three fixed things: the piece letters, the move generator and
the attack test. The Jackson piece is written into all three. A mod system needs
a table of piece kinds that those three functions read at run time.

## What a mod holds

```
mod = {
  "id": "m1a2b3", "name": "Dragon chess", "author": "sam", "version": 1,
  "ranked": false,                 # true = games change elo
  "start": "standard" | "jackson" | own 64-letter start board,
  "pieces": [ piece, ... ]
}
piece = {
  "letter": "d",                   # one letter, a-z or A-Z / unique lower case
  "name": "Dragon",
  "glyph": "🜲",                    # any text shown on the square
  "value": 700,                    # for the computer only
  "royal": false,                  # true = the king of that side
  "move": [ rule, ... ],           # squares it can move to
  "attack": [ rule, ... ],         # squares it attacks (check and capture)
  "flags": { "jump": false, "promotes": false }
}
rule = { "kind": "leap" | "slide" | "hop" | "any_empty", ... }
```

### Movement rules

- `slide`: directions from `[[1,0],[-1,0],[0,1],[0,-1],[1,1],...]`; it stops at
  the first piece, and may capture an enemy piece there.
- `leap`: a fixed list of offsets, like the knight `[[1,2],[2,1],...]`.
- `hop`: like a leap, but it may jump over pieces.
- `any_empty`: any empty square on the board. This is the Jackson jump.
- `range`: a maximum number of steps for `slide` and `leap`.

### Attack rules

An attack rule is separate from the move rule, so a piece can move one way and
give check another way. A pawn is the usual example: it moves forward and
attacks diagonally. The default is `attack = move`.

- `"same"`: attack exactly where it can move.
- `"only"`: attack but never move there, for example a pawn's diagonal.
- `"none"`: a piece that never attacks, for example a wall.

`attacked()` in `rules.py` must read the attack list of every piece kind. If a
mod adds a piece, the check test must know it, or the king can be "safe" in a
square that is in fact attacked.

## Work in four phases

1. **Piece table (no UI).** Move the letters, `VALUES`, `_pseudo()` and
   `attacked()` to a `piece` description that `rules.py` reads. Make the
   Jackson piece a built-in entry in that table. The Jackson game must play
   exactly as it does today; the standard mode is the proof.
2. **Rules files.** `mods.py`: load and save mods in the same store as the
   accounts, check a mod (one royal piece per side, every letter known, every
   offset inside the board, no rule that lets a piece capture its own king),
   and build a `Position` from a mod. Add `Game(mod=...)` in `server.py`.
3. **Builder page.** A second page, `builder.html`, with an 8x8 board:
   - click a square to add a step, `Shift`+click for a slide;
   - a jump switch, a capture switch, a move/attack switch;
   - a name, a letter, a glyph, a value and a live "what it attacks" overlay;
   - **Test** puts the piece on a board against a king, so the player can see
     the moves before saving;
   - **Save** sends the mod to the server.
   The board drawing code can come from `index.html`; keep it in one shared
   `<script>` file when this starts.
4. **Play a mod.** A "Mods" list in the lobby: pick a mod, then host, join or
   play the computer. A game view shows the mod name. The computer engine
   needs a fallback: Stockfish only understands standard chess, so mod games
   use the built-in search with the mod's piece values.

## Rules to keep the game fair

- The server always checks moves. A mod changes the rules, never the checks.
- Elo changes only for a mod marked `ranked` by the server, and only between
  two logged-in players. Unranked mods stay out of the leaderboard, or get
  their own leaderboard per mod later.
- A save must pass the checker on the server; the browser copy is only a
  helper.
- Limit a move list to about 64 moves per piece, so one mod cannot slow the
  server down.

## Test plan

- Standard chess perft: depth 1 = 20, depth 2 = 400, depth 3 = 8902. It proves
  the new piece table still gives the real rules.
- Jackson moves before and after the change must match.
- A mod with a leaping piece gives check through a blocker only when
  `jump`/`hop` says so.
- A mod with no royal piece is rejected.

## First mod to ship

**Jackson chess**, built with the builder as a normal mod. That proves the
system can hold the game that exists today.
