# Mod system

The mod builder is built. Press **Mod builder** in the menu to open
`builder.html`. This file describes what a mod holds and how the game plays it.

## What a mod holds

```
mod = {
  "id": "m1a2b3c4", "name": "Dragon chess", "author": "sam", "about": "...",
  "unranked": true,
  "pieces": {
    "d": {
      "letter": "d", "name": "Dragon", "value": 700,
      "royal": false, "mobile": true, "mirror": true,
      "image_white": "data:image/...", "image_black": "data:image/...",
      "custom_image": false,          # false = a picture was generated
      "moves": [rule, ...],
      "attacks": "same" | "none" | [rule, ...]
    }, ...
  },
  "start": [ {"k": "k", "c": "w", "x": 14, "y": 14}, ... ],
  "sounds": {
    "select": {"audio": null, "tone": "click"},
    "move": {"audio": "data:audio/...", "tone": null}, ...
  }
}
rule = {"kind": "leap", "offsets": [[dx, dy], ...], "jump": true}
     | {"kind": "slide", "dirs": [[dx, dy], ...], "range": 0, "jump": false}
     | {"kind": "any_empty"}
```

## The 15x15 board

Positions are integer points on a 15x15 lattice, from 0 to 14 on each side.
Even coordinates are the centres of the 64 squares (0,0 is a8; 14,14 is h1).
Odd coordinates sit on a square edge or corner, so pieces can start and move
between squares. The page draws the 8x8 squares and lays the pieces and click
points over them at `(coord + 1) / 16` of the board width.

## Movement and attacks

- `leap`: a fixed list of offsets. With `jump` off, long leaps stop at the
  first piece on the line between the start and the target. Knight-style
  offsets have no lattice point in between.
- `slide`: repeats a primitive direction up to `range` cells (0 = any
  distance). It stops at the first piece unless `jump` is on. It may land on
  an empty cell (move) or an enemy piece (capture).
- `any_empty`: the Jackson jump. It can move to any empty square centre, and
  as an attack it reaches every point that is not occupied by its own side.
- A piece's **move** rules give quiet moves only. Its **attack** rules give
  captures and check. `attacks: "same"` uses the move rules for both,
  `"none"` means it never attacks or captures. A custom attack list can differ
  from the move list, like a pawn moving forward and attacking diagonally.
- `mobile: false` turns off all moves. With `attacks: "same"` it is a wall;
  with a custom attack list it can still attack without moving.
- `mirror: true` flips `dy` for Black.
- `royal: true` marks the king of that side. A move is legal only when it
  leaves every royal piece of the mover safe. Each side needs a royal piece on
  the starting board.
- Custom modes do not use castling, en passant or pawn promotion. The rules
  engine is in `mods.py` and does not share the Jackson chess move code.

## Limits and checks

- A mod can hold 16 piece kinds, 64 starting pieces, 64 move/attack targets per
  list, one picture per piece, and seven sound events.
- Uploaded pictures are resized in the builder and stored as data URLs; pieces
  without a picture get a generated SVG badge for White and Black.
- Sounds can be an uploaded audio data URL or a generated tone: `click`, `pop`,
  `thud`, `chime`, `buzz` or `trill`.
- The server checks every mod again before saving (`mods.clean_mod`). The
  browser copy is only a helper.
- Mods are stored in the same document as the accounts (`accounts.mods`), so
  they persist through `store.py` (JSON file and MongoDB Atlas).

## Playing and challenging

- **Add to drop-down** stores a pinned mode on the player's account
  (`mod-pin`). Pinned modes appear in the lobby mode list and the Friends
  challenge list as `mod:<id>`.
- Custom games are always unrated: `Game.rate()` never changes elo for a mod,
  but its challenge card is removed when the game ends.
- A custom challenge stores `variant = "mod:<id>"`. When accepted, the server
  builds the game with a copy of that mod.
- View updates carry the mod id, the piece list with lattice coordinates, and
  the last sound event (`move`, `capture`, `check`, `checkmate`, `end`). The
  page fetches the full mod once and plays its sounds for selects, moves,
  checks, game end and emotes.
- Rematch keeps the same mod. Coach games are only for Jackson and Standard
  chess.
