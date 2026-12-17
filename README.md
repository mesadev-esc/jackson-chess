# Jackson Chess

A browser-based chess variant with the Jackson piece, a normal chess mode, online join-code multiplayer, accounts with elo ratings and a leaderboard, coach games with hints, retries and a game review, in-game emotes, and a Mod builder for custom modes with custom pieces, positions between squares and custom sounds.

## Deploy on Render

This is a **web service**, not a static site: Python handles game state, join codes, moves, and computer turns.

1. Extract this ZIP.
2. Put the `JacksonChess` folder in a GitHub repository (or create a new repository from these files).
3. In Render, choose **New → Web Service** and connect that repository.
4. Render should detect `render.yaml`. If configuring manually:
   - Runtime: Python
   - Build command: `pip install -r requirements.txt`
   - Start command: `python server.py`
5. Deploy. Open the `onrender.com` URL.

The server binds to `0.0.0.0` and reads Render's `PORT` environment variable automatically.

**Important:** Render's standard Web Service deployment is connected to a Git repository or public repository URL; it does not deploy a Python web service by simply dragging a ZIP onto a static-site upload page. The ZIP is ready to extract and push to GitHub. Do not choose Static Site because it cannot run this Python game server.

## Put the page on Vercel (many links, one server)

The page can live on Vercel. The game server stays on Render, because the server holds the games and the accounts. Every Vercel site then calls that one server, so all links share the same accounts, elo and leaderboard. Two players can also use two different links in the same game.

Do not make a second copy of the server for a second link. Each copy saves the whole player document to Atlas, so the last copy to save would remove the other copy's players.

1. Keep the Render service as the only server. Its address is the `SERVER` constant near the top of the script in `index.html`. Change that one line if the service moves.
2. In Vercel choose **Add New → Project**, import the same GitHub repository, and set **Root Directory** to the folder that holds `index.html`. Use **Framework Preset: Other** and **Output Directory: `.`**. Leave the build command empty.
3. Vercel gives each project one link (`name.vercel.app`). For more links, import the same repository again as another project. Repeat for each link you want.
4. On each project open **Settings → Git** and check that **Production Branch** is `main`. Vercel then makes a new deploy on every push to `main`, so one merge updates every link.

`server.py` sends `Access-Control-Allow-Origin: *` and answers the `OPTIONS` check, so a page on another domain can call it. Login uses a token in the request, not a cookie, so open access is safe. To allow only your own links, replace `*` in `server.py` with the Vercel link.

A page opened from a local server (`http://localhost:8000` or `127.0.0.1`) calls the server that served it, so local play with `python server.py` still works. A page opened as a file on your computer (`file://.../index.html`, for example by a double-click) has no server of its own, so it calls the Render server too. It needs internet access, and accounts there are the same as on the hosted links. `builder.html` follows the same rule.

## Accounts, elo and the leaderboard

- Anyone can sign up with a username and a password of 6 or more characters. Every new account starts at elo 350.
- Passwords are stored as salted PBKDF2-SHA256 hashes in `accounts.json`. Plain passwords are never saved.
- Only online games where **both** players are logged in change elo. Coach games and games with a guest never change it. The page sends your login with coach games, so a logged-in player stays logged in there and never sees the guest line.
- A game is rated once, at the moment it ends (checkmate, stalemate, draw, resignation). The result cannot be counted twice.
- The rating change uses the standard Elo formula that chess.com describes, with K = 20 and a 400 point cap on the rating gap:
  `expected = 1 / (1 + 10 ^ ((opponent elo - your elo) / 400))` and `new elo = old elo + round(20 * (score - expected))`, where score is 1 for a win, 0.5 for a draw and 0 for a loss. Ratings do not go below 100.
- The leaderboard shows the top 20 accounts by elo. Ties go to the player with more games.

## Friends and challenges

- Log in, then press **Friends** in the menu. Add a player by username, or press **Add friend** next to a name on the leaderboard.
- The other player sees the request on their Friends page and can **Accept** or **Decline**. You can take a request back.
- Each friend has a **Challenge** button. A challenge makes a game: rated for Jackson chess and Standard chess, unrated for custom modes. The player who sends it is White, the friend is Black. You can challenge friends only, so nobody can force a game on a stranger.
- The friend gets a notice card on their Friends page: **Accept** starts the game at once, **Decline** removes it. The card stays for 7 days, so they can answer it later.
- When the game ends, the card goes away and both players get the elo change as usual.

## Game modes

Pick a mode before you host or join a game:

- **Jackson chess** is the variant with the Jackson piece. It jumps to any empty square, and it captures and gives check like a queen.
- **Standard chess** is normal chess. Every other rule is the same.
- **Custom modes** are made in the Mod builder (next section). They are always unrated.

A friend challenge carries the mode that the sender picks on the Friends page. Elo works the same way in Jackson chess and Standard chess. Custom modes never change elo.

## Custom game modes (Mod builder)

Press **Mod builder** in the menu to open `builder.html`. Log in to save modes.

`builder.html` works like `index.html` without a local server. Put it in the same folder as `index.html` and open it as a file (double-click, `file://...`) or from any static host. It calls the Render server for login, saved modes and the mod list, so it needs internet access. The **Mod builder** button on the main page opens `builder.html` beside it, and the **Back to Jackson Chess** link returns to `index.html`.

- **Pieces:** add a piece, give it a name, letter, value and picture. Upload a picture, or leave it empty and the game generates one from the piece letter for White and Black. Set **Royal** for the king of each side, **Can move** off for a wall, and **Mirror moves for Black** to turn the piece for the other side.
- **Movement:** use the 15x15 grid around the piece. Click a cell with **Leap** to jump to that offset, use **Slide** for a direction that repeats, and **Erase** to remove. Set a slide range, **Jump over pieces**, or **Jump to any empty square** (the Jackson jump). **Attacks** can be the same as moves, separate attack squares (like a pawn that moves straight and captures diagonally), or none. Presets fill common chess pieces, the Jackson piece and a wall.
- **Positions between squares:** the board has a 15x15 lattice of positions. Even coordinates are square centres and odd coordinates are points between squares. The starting board lets you click any dot, so a piece can start between squares, corners or on a square centre. Moves can land on any of these points. A slide steps one lattice cell at a time, so it can stop on square centres or between squares.
- **Starting board:** place pieces for either colour on any dot. **Standard start** and **Jackson start** fill a normal opening board. Each side needs at least one royal piece.
- **Sound effects:** every game with the mode uses its own sounds for select, move, capture, check, checkmate, game end and emote. Upload a short audio clip or pick a generated tone. Uploaded clips and pictures are saved inside the mode.
- **Save and drop-down:** **Add this mode to the game-mode drop-down** puts it in the mode list on the main page and in the Friends challenge list. Press **Save mode** to keep it. The lobby also has a Custom game modes list with **Add to drop-down** / **Remove from drop-down** buttons.
- **Play and challenge:** host an online game with the mode and share the code, or challenge a friend with it on the Friends page. Custom modes are unrated. Coach games are for Jackson chess and Standard chess only.
- **Limits:** a mod can have up to 16 piece kinds, 64 starting pieces, 64 move/attack targets per list, and about 150 KB per picture or sound clip. Moves are checked on the server. Custom modes do not use castling, en passant or pawn promotion; build those behaviours with move and attack rules.

## Coaches

Press **Play a coach** to play an unrated game against one of the coaches. Each coach has their own elo and voice. A coach card sits to the right of the board during the game. Milo has his own card on the left, and it shows only when he turns up.

- **Uncle Jackson** (elo 350): the original Jackson Chess coach. Kind, and calls you "kiddo".
- **Old Dominion** (elo 600): The Amazing Fabulous Country Music Band. Talks about the band and the road.
- **Kevin** (elo 800): an ordinary guy. Short, simple advice.
- **Evil Levy** (elo 1300): Gotham Chess, but evil. Loud, sarcastic, and loves your blunders.
- **Milo** never plays. He turns up at random moments in any coach game and tells you the worst move you could make. A green arrow shows his move on the board. Do not play it.

Pick a **Coach tone** (Kind, Balanced or Savage) to change how the coach says things, and leave **Adaptive difficulty** on to let the coach's strength follow your own elo and your form in the game. A logged-in player starts from their account elo; a guest starts from 350.

In a coach game:

- After each of your moves the coach reacts with a label: **Brilliant** (a good sacrifice), **Best**, **Good**, **Inaccuracy**, **Mistake** or **Blunder**. It also warns you when one of your pieces can be taken. Beginners hear tips about king safety and basic tactics; higher-rated players hear about pawn structure and piece activity.
- The **evaluation bar** sits to the left of the board. The **Help** list in the coach card sets how much more help you get: **Low** shows only the bar; **Medium** adds orange threat arrows; **High** adds a green arrow for the best move.
- **Hint** asks the coach for a move. The squares and an arrow of the suggested move are green.
- **Take back** undoes your last move and the coach's reply.
- After a Mistake or a Blunder, the coach offers **Try again**. Take your move back, look for a better move, and press **Show best move** when you want the answer. If your next move is good, the coach says so.
- **Emotes** work in coach games too. Everyone in the game sees the emoji you sent.
- When the game ends, the coach says a last line and **Game review** lists every move you made with its label, plus a short summary.

Coach games never change elo. The coach list and its strength live in `coaches.py`. The old `level` option (`easy`, `medium`, `hard`) still works on the server for old links, but the page no longer shows it.

### Coach pictures

Put the coach pictures in the `coach-icons` folder next to `server.py`. The server matches each picture to a coach by the words in the file name, so `Uncle Jackson.png`, `old-dominion.jpg`, `Kevin.webp`, `Evil-Levy.png` and `milo.png` all work (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif` or `.svg`). The pictures appear in the coach list and on the coach and Milo cards. When a coach has no picture, the page shows a circle with the coach's initials. Files are served from `/coach-icons/<file name>`.

## Emotes

In any game, press one of the six emote buttons under the board (👍 Like, 😂 Laugh, 😮 Wow, 😢 Sad, 😡 Angry, 👋 Wave). The emote you pressed pops up over the board for you and for the other player for a few seconds. The server ignores unknown emote values.

## Rematch and checkmate

When a game ends, a banner shows over the board. After a checkmate the banner also shows a short GIF. The **Rematch** button starts a new game with the same settings: in a coach game a new game with the same coach, tone and mode; in an online game the other player sees **Join rematch** and joins the new game.

## Pawn promotion

When a pawn reaches the last rank, a **Promote your pawn** panel opens over the board. Pick queen, rook, bishop or knight. The piece buttons use the piece design chosen in Settings.

## Board, themes and piece designs

- The board shows the rank numbers (1–8) on the left side and the file letters (a–h) on the bottom side. They turn with the board when you play Black.
- Press **Settings** in the menu to pick a board theme (Blue, Green, Brown, Purple, Grey or Custom) and a piece design (Default, Chess.com or Lichess). A small board shows the result as you choose.
- **Custom** shows two colour pickers for the light squares and the dark squares. The letters and numbers on the board switch between dark and light text so they stay readable.
- **Background image** lets you upload a picture behind the board. A square (1:1) picture fills the board. Any other shape is sized to fit inside the square with its own shape kept, centred, so it always fits the board. The squares are drawn see-through over the picture so the pieces stay clear. Press **No picture** or **Remove picture** to go back to plain squares. The picture is kept in this browser with the rest of your look settings.
- The choices are saved in your browser under the `jc-look` key in localStorage. Each browser keeps its own look, and the choices do not change your account or elo. Blue and Default are the original look.
- The Chess.com style uses the piece images from `https://assets-themes.chess.com/image/ejgfv/150/<colour><piece>.png` (for example `wp.png`). The images are saved inside `index.html` as PNG data, so the board needs no extra network calls. The Lichess style uses the "cburnett" piece set by Colin M.L. Burnett (GPLv2+) from the [lichess-org/lila](https://github.com/lichess-org/lila) project.

## Keep your data when the site is updated

Accounts, elo, friends and challenges live in one document, and `store.py` writes it in two places:

1. **The JSON file**, `accounts.json` next to `server.py`. Set `ACCOUNTS_PATH` to move it. The write is atomic, so a crash cannot leave half a file.
2. **MongoDB Atlas**, when the `MONGODB_URI` environment variable is set. Atlas is not part of the server disk, so the data stays when Render deploys a new version of the site.

A free Render web service loses its local files on each deploy, so set `MONGODB_URI` before you merge updates that hold real player data. Steps:

1. Make a free cluster on [MongoDB Atlas](https://www.mongodb.com/cloud/atlas) and a database user.
2. Allow access from `0.0.0.0/0` (Render addresses change).
3. Copy the connection string, for example `mongodb+srv://user:pass@cluster.example.mongodb.net`.
4. In Render, open the service, then **Environment**, and add `MONGODB_URI` with that string. The database name defaults to `jackson_chess`; set `MONGODB_DB` to change it.
5. If the password holds `@`, `:` or `/`, write it encoded: `@` becomes `%40`.
6. Open `/health` on the site and look at `atlas`. See the next section.

`pymongo` is only imported when `MONGODB_URI` is set. Without it the game uses the JSON file and works as before. The JSON file is written before the database, so a database outage cannot lose a finished game.

`requirements.txt` also installs `dnspython`, because a `mongodb+srv://` address needs it.

If the database cannot be read at startup, the game starts with the JSON file and keeps trying. Players that exist only in the file are copied up on the next save. A save never replaces a database that holds players with an empty document.

### Check that the database is in use

Open `https://your-site.onrender.com/health`. It prints the store in use:

- `"atlas": "on"` and a recent `"last_save"` mean the database holds the data. `"users_in_database"` is the number of players in it.
- `"atlas": "error"` means the address or the password is wrong, or the network access list blocks Render. `"detail"` gives the reason.
- `"atlas": "off"` means `MONGODB_URI` is not set on the service.

The Render log shows the same line at startup, as `Data check:`.

Do not put `accounts.json` in Git; it holds password hashes.

## Play online

- One player opens the public Render URL and selects **Host an online game**.
- Share the four-character game code with the other player.
- The other player opens the same public URL, enters the code, and selects **Join game**.
- The host is White; the joining player is Black.
- No shared Wi-Fi is required. Both players only need internet access.

The game uses in-memory sessions. A game ends if the Render service restarts, redeploys, or spins down. For a small casual game this is simple; for durable games or multiple server instances, add shared storage (such as Redis or a database).

## Run locally

Requires Python 3.10+.

```bash
python server.py
```

Open http://localhost:8000. For another device on your Wi-Fi, open the LAN address shown by your operating system / terminal. For internet play, deploy the server publicly and share its URL and game code.

## Stockfish

Stockfish is optional. If available on the host, Jackson Chess uses it for positions without a Jackson piece. Otherwise, the built-in Jackson engine is used. Set `STOCKFISH_PATH` to the Stockfish executable path if it is not on PATH.

Render deployment does not bundle Stockfish; the built-in engine works without it.

## Files

- `server.py` — HTTP server and multiplayer game sessions
- `accounts.py` — sign up, login, elo ratings, leaderboard, friends and challenges
- `store.py` — where the player data is kept: JSON file and MongoDB Atlas
- `rules.py` — chess and Jackson rules
- `ai.py` — Stockfish integration and built-in search
- `coaches.py` — the coaches, adaptive strength, their lines, hints, retries, the post-game review and Milo
- `coach-icons/` — the coach pictures (optional; matched by file name)
- `index.html` — responsive browser interface, including board themes, piece designs and custom-mode play
- `builder.html` — the Mod builder page (pieces, movement, starting board, sounds, drop-down pin)
- `mods.py` — custom mode storage, checks, generated piece pictures and the 15x15 custom rules engine
- `render.yaml` — Render Blueprint configuration
- `MODS.md` — notes on the mod system and how the builder works
