# ChessVision

**See a chess position clearly, get a move suggestion, and study your games — right from your own computer.**

ChessVision reads chessboards from your screen, screenshots, and photos. It can show a move on the
result board or draw it directly over your chess app on macOS.

> **Use engine suggestions for learning and practice, not in rated games against people.**

## Get started

### 1. Start ChessVision

From the project folder, run:

```bash
./start.sh
```

Your browser opens the local app, normally at **http://localhost:8000**. If that port is already
running ChessVision, the launcher reuses it. If another app has the port, ChessVision automatically
finds a free one; it never kills unrelated processes.

### 2. Choose how to use it

| What you want | Choose this in the app |
|---|---|
| Put move hints over your actual chess app *(macOS)* | **Start on-screen hints** |
| Read a shared browser tab, screenshot, or board photo | **Analyze a board on this page** |

For the macOS overlay, allow **Screen Recording** for Terminal, iTerm, or VS Code if macOS asks.
The overlay has a small panel for choosing White, Black, or Off. Move suggestions need Stockfish.

### 3. See a move

Share a browser tab or choose a picture. ChessVision shows the position it read; if Stockfish is
installed, it also shows a suggested move. If it joins a game with an unknown turn, it assumes the
selected color is to move until it can track a legal move. Check the pieces and turn before using a
suggestion; en passant is unavailable while move history is unknown.

## What you can do

- **Read a board:** detect squares and pieces, show the position as FEN, and open it in Lichess.
- **See hints on the real board (macOS):** show a transparent arrow over the chess app you are using.
- **Study your games:** import PGN files, review moves with Stockfish, and practise mistakes.
- **Read a physical board:** take a photo and tap its four corners to straighten it for analysis.
- **Keep your study local:** games, reviews, and puzzle progress are saved on this computer.

## On-screen overlay on macOS

The **Start on-screen hints** button runs the same overlay as this terminal command:

```bash
./start.sh overlay --side bottom --panel
```

The overlay draws over the real chessboard and lets mouse clicks pass through. Use its panel to
choose **Off**, **Bottom**, **White**, or **Black**. When the full starting position is visible, it
automatically learns the site's piece style. Stop it with **Stop on-screen hints** in the web app, or
press **Ctrl+C** if you started it from Terminal.

If the overlay cannot see the board, make sure Screen Recording is allowed for the app that started
ChessVision. The overlay is available only on macOS; the browser-based reader works on other systems.

## Use a phone on the same Wi-Fi

The computer runs ChessVision; the phone sends it a screenshot or board photo.

1. Connect the phone and computer to the same trusted Wi-Fi.
2. On the computer, run:

   ```bash
   ./start.sh web --host 0.0.0.0
   ```

3. Scan the QR code on the computer's ChessVision page, or open the **Phone access URL** printed
   in the terminal. Keep this private.
4. Choose **Choose screenshot** or **Take board photo** on the phone.

LAN mode is optional and uses a private access token, but the connection is not encrypted. Use a
trusted network only. Do not forward the port or expose ChessVision to the public internet. The
normal `./start.sh` command is local to your computer and does not enable LAN access.

## Stockfish (optional)

ChessVision can read a board without Stockfish. To get move suggestions, install Stockfish:

```bash
brew install stockfish
```

On other systems, install a trusted build and provide its path with `--stockfish PATH` or the
`STOCKFISH` environment variable.

## Help ChessVision read a piece set

Chess sites draw pieces differently. ChessVision learns many styles automatically from a starting
position. If a board is read incorrectly:

1. Open **Pieces look wrong? Teach me** in the web app.
2. Enter the correct FEN for the visible board.
3. Preview the changes, then confirm them.

The macOS overlay can also teach from its small panel. Learned piece styles are saved locally and
shared with the web app.

## Study games

Open **Study past games** in the web app to import one PGN game at a time (up to 2 MB). With
Stockfish installed, ChessVision can review the game, download an annotated PGN, create puzzles
from large mistakes, and summarize your opening lines.

Game files, reviews, and puzzle progress stay in the computer's ChessVision data folder. Set
`CHESSVISION_DATA_DIR` before starting the app to choose a different local folder. Nothing syncs to
a cloud service.

## Commands

| Command | What it does |
|---|---|
| `./start.sh` | Start the local web app |
| `./start.sh overlay --side bottom --panel` | Start the macOS on-screen overlay |
| `./start.sh live` | Open a live preview window |
| `./start.sh image screenshot.png` | Analyze an image file |
| `./start.sh calibrate` | Learn a site's pieces from a starting position |
| `./start.sh monitors` | List available screens |

For example, use `./start.sh web --port 8080` to choose another web-app port. If it is busy,
ChessVision automatically finds a free port. Add `--monitor 2` to
overlay/live commands to use a second screen. Run `./start.sh overlay --help` or `./start.sh web --help`
to see more options.

## Limits and safety

- A still image cannot always show whose turn it is or whether castling/en-passant is allowed.
- Physical-board photos need all four corners selected; glare, blocked corners, and unusual pieces
  can cause mistakes.
- Drawings and arrows already on a board may confuse piece reading.
- Always check the displayed position before trusting an engine suggestion.
- Engine hints are for study, puzzles, and bots—not rated games against people.

## Developers

Python 3.10 or newer is required. `./start.sh` creates a virtual environment and installs the
project's dependencies when needed. To set up manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

Run the tests with:

```bash
python -m pytest -q
```

GitHub Actions tests pushes and pull requests to `pre-prod` and `production` on Python 3.10 and 3.12.
When changes reach `production` and tests pass, the workflow creates a `prod-N` GitHub Release. It
does not deploy the app to a server.

<details>
<summary>How board reading works</summary>

ChessVision finds the board grid, maps its 64 squares, and recognizes pieces using their shapes and
colors. Calibrated piece samples help it adapt to different websites and themes. The same detector
is used by the web app, live preview, image command, and macOS overlay.

</details>
