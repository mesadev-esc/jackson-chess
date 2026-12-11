# Jackson Chess

A browser-based chess variant with the Jackson piece, online join-code multiplayer, accounts with elo ratings and a leaderboard, and a computer opponent.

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

## Accounts, elo and the leaderboard

- Anyone can sign up with a username and a password of 6 or more characters. Every new account starts at elo 350.
- Passwords are stored as salted PBKDF2-SHA256 hashes in `accounts.json`. Plain passwords are never saved.
- Only online games where **both** players are logged in change elo. Games against the computer and games with a guest never change it.
- A game is rated once, at the moment it ends (checkmate, stalemate, draw, resignation). The result cannot be counted twice.
- The rating change uses the standard Elo formula that chess.com describes, with K = 20 and a 400 point cap on the rating gap:
  `expected = 1 / (1 + 10 ^ ((opponent elo - your elo) / 400))` and `new elo = old elo + round(20 * (score - expected))`, where score is 1 for a win, 0.5 for a draw and 0 for a loss. Ratings do not go below 100.
- The leaderboard shows the top 20 accounts by elo. Ties go to the player with more games.

## Friends and challenges

- Log in, then press **Friends** in the menu. Add a player by username, or press **Add friend** next to a name on the leaderboard.
- The other player sees the request on their Friends page and can **Accept** or **Decline**. You can take a request back.
- Each friend has a **Challenge** button. A challenge makes a rated game: the player who sends it is White, the friend is Black. You can challenge friends only, so nobody can force a game on a stranger.
- The friend gets a notice card on their Friends page: **Accept** starts the game at once, **Decline** removes it. The card stays for 7 days, so they can answer it later.
- When the game ends, the card goes away and both players get the elo change as usual.

**Storage:** accounts live in `accounts.json` next to `server.py`. Set `ACCOUNTS_PATH` to keep that file somewhere else. Render's free web services lose local files on each deploy or restart, so accounts and elo reset then. Use a persistent disk or a database for accounts that must last.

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
- `rules.py` — chess and Jackson rules
- `ai.py` — Stockfish integration and built-in search
- `index.html` — responsive browser interface
- `render.yaml` — Render Blueprint configuration
