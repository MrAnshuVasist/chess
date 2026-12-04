# Changelog

- **Board hints extension 2.0:** the extension now captures the chess tab itself and draws the
  suggested move over the board, without the ChessVision tab or screen sharing. It starts
  automatically on chess.com and lichess.org, works with a hosted server through an options
  page (address and token, sent as `Authorization: Bearer`), and hides its arrow while
  capturing so it never reads its own drawing.
- **Online hosting:** add a `Dockerfile`, `render.yaml`, and a container entry point that
  detects the public host on Render, Hugging Face Spaces, and Fly.io. Hosted mode accepts
  configured host names behind an HTTPS proxy, sets a `Secure` access cookie, takes a fixed
  token from `CHESSVISION_ACCESS_TOKEN`, stores data under `/data`, and exposes `/healthz`.
  The token is removed from the address bar after the first visit.
- **Speed and fixes:** template matching is vectorized (about 3x faster per frame); templates
  are cached instead of reloaded; puzzle answers in SAN are accepted; damaged saved files no
  longer break the game and puzzle lists; the macOS overlay no longer blocks on Stockfish.
- **Turn tracking and hints:** recover mid-game turn only when one legal move explains
  the next observed board; block suggestions while turn is unknown or for the wrong side.
  Infer castling rights from home squares with a visible opt-out, and keep en passant
  history-dependent. Illegal positions are reported. Uncertain readings warn with square
  names instead of suppressing hints; users can correct a square or preview/confirm FEN teaching.
- **Board reading and learning:** refine locked board bounds and redetect after material shifts;
  improve orientation cues; reject FEN teaching with more than one occupancy mismatch or
  detected-color disagreement; mark forced kings uncertain. Learned templates are capped
  and stored by board palette so learning one style does not replace another.
- **Browser overlay:** add an MV3 Chrome/Edge extension. Attach explicitly with its toolbar
  button on the board tab; only browser-tab shares are forwarded. The overlay clears when
  hidden and expires after 2.5 seconds without an update. A Worker timer now paces capture
  requests while the reader page is hidden.
- **HTTP and frontend:** validate Host/Origin and a required POST header, bound socket read
  time, improve request errors, clear stale results, prevent duplicate sharing, and document
  that application tracking state is shared among clients.
- **Setup and docs:** clarify browser-tab sharing, LAN token/cookie behavior, native macOS
  overlay, and the live-mode interval command; remove the obsolete Python-version marker
  from the macOS dependency.
- **Tests:** add legal-game endgame cases across five generated themes, tracking recovery,
  correction/teaching, locked-board shifts, request validation, and socket-timeout coverage.

## Additional verification

- The local browser upload flow returned a board FEN, and a starting-position upload produced
  a Stockfish move suggestion. Selecting the wrong side showed the wait status with no move;
  a mid-game upload with unknown turn also withheld the move.
- Mid-game recovery was verified in the browser: after a one-ply legal change from the bundled
  mid-game sample, the app changed from unknown turn to Black to move and Stockfish returned
  `Nxh5`.
- The installed Stockfish binary returned a valid UCI move for the starting position.
- macOS Screen Recording preflight reports permission granted; this checks permission only,
  not the native overlay window.

## Not verified here

- Real chess.com/Lichess screenshots and unseen piece designs (no real-site fixtures were
  available in the workspace).
- The extension in a real Chrome/Edge session, including the requested hidden-tab run over
  six minutes.
- Native macOS overlay rendering and interaction.
