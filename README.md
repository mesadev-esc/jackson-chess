# Jackson Chess

A browser-based chess variant with the Jackson piece, online join-code multiplayer, and a computer opponent.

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
- `rules.py` — chess and Jackson rules
- `ai.py` — Stockfish integration and built-in search
- `index.html` — responsive browser interface
- `render.yaml` — Render Blueprint configuration
