# Chess Board Detector

Finds a chess board anywhere on your screen (any site, any theme), maps all 64 squares
(a1–h8), recognizes the pieces and gives you the position as FEN + a lichess analysis link.

## Setup (macOS)

Python 3.10 or newer is required.

```bash
cd chess
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

macOS needs screen-capture permission the first time:
**System Settings → Privacy & Security → Screen Recording → enable your Terminal / iTerm / VS Code**,
then restart that app.

## Quick start (web app - easiest)

```bash
./start.sh
```

Your browser opens **http://localhost:8000**. Click **Share screen** and choose the tab with a chess
board, or choose a screenshot/photo. The page shows the board and, when Stockfish is installed, a
green arrow for the suggested move. Use **Show suggested move** to turn the arrow on or off. On a
phone connected using LAN mode, choose a photo of a real board. The optional extension draws the
suggestion over the shared browser tab; it does not support window or screen shares.

To see move suggestions **over the actual on-screen chessboard** on macOS, run this instead:

```bash
./start.sh overlay --side bottom --panel
```

The transparent overlay stays above your chess window, and the panel lets you switch between
Bottom, White, Black, and Off without opening the localhost page. For an unfamiliar piece design,
enter the visible position's correct FEN in the panel and click **Teach**. The learned samples are
saved and reused by the overlay and web app. Grant Screen Recording permission to your terminal
(or VS Code) when macOS asks. Use engine hints for analysis, puzzles, and bots—not rated games
against people.

- **Best-move hints** need Stockfish, which is optional and is not bundled with this project. Install
  it with `brew install stockfish`, put its executable in the `engine/` folder (or `~/Downloads`),
  or pass `--stockfish /path/to/stockfish`. Without it the app still reads the board.
- **Piece styles:** every site draws pieces differently. The app learns them by itself when it sees a
  starting position. For a puzzle screenshot use *Pieces look wrong? Teach me* on the page and type the
  correct FEN, preview it, then confirm; learned samples are retained separately by board style.
  In the on-screen overlay, use
  `--panel`, enter the correct FEN for the visible position, and click **Teach**.
- Wrong readings are auto-repaired when impossible (one king per side, no pawns on the first/last rank).
- **Browser extension:** open `chrome://extensions`, enable Developer mode, choose **Load unpacked**,
  and select this project's `extension/` folder. While on the board tab, click the extension's toolbar
  button to attach the overlay to that tab. Then start sharing that exact tab from the localhost page.
  The extension never guesses which tab is shared; it only draws on the tab you explicitly attached.
- The native macOS overlay (`./start.sh overlay --side bottom --panel`) remains available as an alternative.

(If it says "permission denied": `chmod +x start.sh`.)

Other modes (overlay on macOS, live preview window, image files) are described below.

## Use your phone on the same Wi-Fi

The laptop runs the Python detector and Stockfish; your phone opens the page and
displays the result. The phone sends its selected screenshot/photo to the laptop
over your local Wi-Fi. Images are not sent to a cloud service.

1. Connect the laptop and phone to the same trusted Wi-Fi network.
2. On the laptop, start LAN mode:

   ```bash
   ./start.sh web --host 0.0.0.0
   ```

3. The terminal prints a **Phone access URL**. Opening it exchanges its run-scoped token for a
   browser cookie; keep the URL private.
4. On the phone page, tap **Choose screenshot** or **Take board photo**, and wait for the
   position and suggestion. If turn history is unknown, the app
   waits for a verified move instead of assuming whose turn it is.

Choose the original board screenshot/photo, not a screenshot of this app's
annotated preview; its grid and move arrow can be mistaken for pieces. If the
page says the piece readings are uncertain, check the displayed position and
teach a known FEN before using a suggestion. For a single screenshot, select
White or Black explicitly if the page says the side to move is unknown.

If macOS asks, allow incoming connections for Python. If the phone cannot load
the page, check that both devices are on the same Wi-Fi and that the laptop's
firewall allows the Python app. LAN mode is protected by a run-scoped token and
browser cookie, but
the connection is not encrypted; use a trusted private network. The app's analysis/tracking state
is shared by all clients connected to the same server. **Do not forward
the port on your router or expose this app to the public internet.**

LAN mode is opt-in. The normal `./start.sh` command still listens on
`127.0.0.1` and is reachable only from the laptop. Screen sharing is intended
for supported desktop browsers; use the printed `localhost` URL on the laptop.
The phone's LAN URL is plain HTTP, so browser screen sharing is unavailable
there; upload a screenshot/photo instead. Mobile screen-sharing support also
varies by browser and operating system.

## Usage

```bash
python main.py                          # web app (default)
python main.py overlay                  # macOS: markings drawn DIRECTLY ON the board
python main.py live                     # separate preview window instead (any OS)
python main.py calibrate                # learn YOUR site's piece set (do this once per site/theme)
python main.py image screenshot.png     # analyze a screenshot, saves *_detected.png
python main.py monitors                 # list monitors (use --monitor 2 for a 2nd screen)
```

Web options can be given without a subcommand too: `python main.py --port 8080` starts the web app
on port 8080.

Useful options:

| Option | Meaning |
|---|---|
| `--orientation white/black` | force which side is at the bottom (default: auto) |
| `--region x,y,w,h` | only watch part of the screen (faster) |
| `python main.py live --interval 0.3` | seconds between captures in live mode |
| `--no-window` | terminal output only, no preview window |

### On-board overlay (macOS)

`python main.py overlay --side bottom` puts a transparent, click-through layer over
your screen and draws on the real board: green outline, grid, square names, the recognized
piece on each square, and a yellow highlight on the last move. You can keep playing; clicks
pass through. FEN is also printed in the terminal. Stop with Ctrl+C.

Options: `--monitor 2`, `--no-names`, `--no-moves`, `--hires` (full Retina capture for small boards),
`--interval 0.4`, `--stable 2` (frames a new position must stay unchanged before it is accepted,
filters out pieces in mid-drag), `--side bottom|white|black` (move suggestions, needs Stockfish),
`--stockfish PATH`, `--think 0.4`, `--threads 2`.
Use `--no-assumed-castling` if you do not want home-square kings/rooks to imply castling rights.

The overlay tracks legal moves (including turn, castling, and en-passant rights) when it sees the
game from the starting position. If it joins mid-game, it waits until one unique legal move explains
the next observed position before recovering the turn. Castling rights inferred from home-square
king/rook placement are labeled as assumptions; use `--no-assumed-castling` to disable them.
Uncertain piece readings are shown as warnings alongside any move suggestion. With `--panel`, enter
a correct FEN for the visible position and click **Teach** to learn an unfamiliar piece set; the
saved samples are shared with the web app. Only the piece
placement field is needed. No fixed template set can guarantee recognition of every unseen design,
so verify the displayed pieces and FEN before relying on a suggestion.

**No extra window by default.** The small Off/Bottom/White/Black control panel is hidden; add `--panel`
to show it. Without it use `--side bottom|white|black` to turn suggestions on.

> Move suggestions are for analysis boards, puzzles and bots. Using an engine in rated games
> against people breaks chess.com / lichess fair-play rules and gets accounts banned.

Preview window keys (`live` mode): `q` quit · `r` re-detect board · `c` calibrate now.

## Calibrate first (important)

The project ships with **generic** piece templates. Every site uses a different piece set, so for
accurate piece types:

1. Open chess.com / lichess (or any site) and show a board in the **starting position**
   (e.g., start a new analysis board).
2. Run `python main.py calibrate` (you get a 3 sec countdown to switch to the browser),
   or press `c` in the live preview.
3. Templates are saved to `templates/custom.npz` and used automatically from then on.

Recalibrate if you change the piece set or theme.

## How it works

1. **Board detection** (`chessvision/board_detector.py`)
   - Candidates come from three sources: big square contours (the board outline), a lattice
     inferred from many same-sized small squares (the cells), and the full image.
   - Each candidate is refined so the 9+9 grid lines land exactly on the strongest
     light/dark edges (an exhaustive search per axis).
   - A checker-pattern test (alternating light/dark cells, sampled at cell corners so pieces
     don't interfere) picks the real board and rejects other UI.
2. **Squares** (`chessvision/position.py`): 8×8 cells mapped to a1–h8; orientation is
   auto-detected from where the white/black pieces are.
3. **Pieces** (`chessvision/pieces.py`)
   - Occupancy: pixels that differ from the square's own color (robust to last-move highlights),
     filtered against move dots and coordinate labels.
   - Color: share of dark pixels inside the piece silhouette, split with 2-means.
   - Type: silhouette + shape matching against the calibrated templates.

## Testing without a screen

```bash
python -m pytest -q tests/test_synthetic.py  # 15 legal endgames, 5 styles, expects >=97% correct
```

Run the complete test suite with:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

## CI and production releases

Pull requests and pushes to `pre-prod` and `production` run the test suite on Python 3.10 and 3.12.
When a commit reaches `production` and both test jobs pass, GitHub automatically creates a release
tagged `prod-N` with generated release notes and source archives. Promote changes by merging
`pre-prod` into `production`; this creates a release only after the production tests pass. This
workflow creates GitHub releases; it does not deploy the app to a server.

```bash
python tools/make_test_board.py test.png --theme brown --flip --fen "<fen>"
python main.py image test.png
```

Themes: green, brown, blue, gray, purple. On 60 random synthetic positions (5 themes,
36–110 px squares, flipped boards, highlights, clutter): 60/60 boards found, 99.8% squares correct.

## Optional Stockfish engine

The Stockfish engine is a separate, optional download so the project stays small. On macOS, install
it with `brew install stockfish`; on other systems, install a trusted build for your platform and
provide its executable path with `--stockfish PATH` or the `STOCKFISH` environment variable.
The app validates that the selected path is an executable file. Engine hints are disabled when no
engine is found.

## Game study

Open the web app and use **Game library and review** to import one PGN game at a time (maximum 2 MB).
Install Stockfish to review a game: ChessVision annotates moves with engine suggestions, exports an
annotated PGN, and creates practice puzzles from moves that lose at least 1.5 pawns. **Opening lines**
summarizes the first eight half-moves and results in your saved games; it does not assign ECO names.

Games, reviews, and puzzle progress stay on this computer in the operating system's ChessVision
application-data folder. To choose another local folder, set `CHESSVISION_DATA_DIR` before starting
the app. PGN files and board photos are not sent to a cloud service.

## Physical board photos

Choose **Physical board photo** and take or select a clear photo. Tap the four board corners clockwise
in the preview, then choose **Rectify and analyze**. The app corrects perspective and runs the normal
board reader; corners need to be visible and in order. The original photo is processed locally and
is not saved. This is still-image support, not live camera tracking.

## Limits

- Screen boards are axis-aligned. Physical-board photos need the four corners selected manually;
  heavy glare, occluded corners, and unfamiliar piece styles can still cause recognition errors.
- Side to move, castling and en passant can't be seen in a static image, so FEN uses `w - - 0 1`.
- Arrows/circles drawn on the board can confuse piece detection.
