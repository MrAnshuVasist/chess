// Draws the suggested move over the chess board in this tab. Runs automatically on chess.com and
// lichess.org (unless turned off in the options), or on any tab after clicking the toolbar button.
if (!globalThis.__chessVisionHints) {
  globalThis.__chessVisionHints = true;
  const INTERVAL_MS = 1000;            // one capture per second (Chrome allows two)
  const RESULT_TIMEOUT_MS = 20000;     // give up on a slow server reply
  const STALE_MS = 4000;               // hide the arrow when updates stop

  const canvas = document.createElement("canvas");
  Object.assign(canvas.style, {
    position: "fixed", inset: "0", width: "100vw", height: "100vh",
    zIndex: "2147483647", pointerEvents: "none"
  });
  (document.documentElement || document.body).appendChild(canvas);

  let enabled = false, waiting = false, waitTimer = null, hideTimer = null, latest = null;

  function clear() {
    canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  }

  function chip(c, text, x, y) {
    c.font = "600 14px system-ui, sans-serif";
    const width = c.measureText(text).width;
    c.fillStyle = "rgba(0, 0, 0, .75)";
    c.fillRect(x, y, width + 16, 24);
    c.fillStyle = "white";
    c.fillText(text, x + 8, y + 17);
  }

  function draw(payload) {
    clearTimeout(hideTimer);
    latest = payload;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(innerWidth * dpr);
    canvas.height = Math.round(innerHeight * dpr);
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, innerWidth, innerHeight);
    if (!enabled) return;
    if (!payload.frame || !payload.board) {
      if (payload.label) chip(c, payload.label, 12, 12);
      hideTimer = setTimeout(clear, STALE_MS);
      return;
    }
    const sx = innerWidth / payload.frame.w, sy = innerHeight / payload.frame.h;
    const b = payload.board;
    const x = b.x * sx, y = b.y * sy, w = b.w * sx, h = b.h * sy;
    const size = Math.max(3, Math.min(w, h) / 80);
    if (payload.arrow) {
      const [x1, y1, x2, y2] = payload.arrow.map((n, i) => n * (i % 2 ? sy : sx));
      c.fillStyle = "rgba(250, 204, 21, .42)";
      for (const [px, py] of [[x1, y1], [x2, y2]]) c.fillRect(px - w / 16, py - h / 16, w / 8, h / 8);
      c.strokeStyle = c.fillStyle = "rgba(22, 200, 60, .92)";
      c.lineWidth = size * 1.7;
      c.lineCap = "round";
      const angle = Math.atan2(y2 - y1, x2 - x1), head = size * 5;
      c.beginPath();
      c.moveTo(x1, y1);
      c.lineTo(x2 - head * 0.6 * Math.cos(angle), y2 - head * 0.6 * Math.sin(angle));
      c.stroke();
      c.beginPath();
      c.moveTo(x2, y2);
      c.lineTo(x2 - head * Math.cos(angle - .45), y2 - head * Math.sin(angle - .45));
      c.lineTo(x2 - head * Math.cos(angle + .45), y2 - head * Math.sin(angle + .45));
      c.closePath();
      c.fill();
    }
    c.strokeStyle = "rgba(34, 197, 94, .6)";
    c.lineWidth = size / 2;
    c.strokeRect(x, y, w, h);
    if (payload.label) chip(c, payload.label, x, Math.max(0, y - 28));
    hideTimer = setTimeout(clear, STALE_MS);
  }

  function frames(n) {
    return new Promise(resolve => {
      const step = () => (--n <= 0 ? resolve() : requestAnimationFrame(step));
      requestAnimationFrame(step);
    });
  }

  async function tick() {
    if (!enabled || waiting || document.visibilityState !== "visible") return;
    waiting = true;
    waitTimer = setTimeout(() => { waiting = false; }, RESULT_TIMEOUT_MS);
    canvas.style.visibility = "hidden";      // never send our own arrow to the board reader
    try {
      await frames(2);
      const reply = await chrome.runtime.sendMessage({type: "cv:capture"});
      if (!reply?.ok) {
        waiting = false;
        clearTimeout(waitTimer);
        if (reply?.error) draw({frame: null, label: `ChessVision: ${reply.error}`});
      }
    } catch {
      waiting = false;                        // extension reloaded: stop quietly
      clearTimeout(waitTimer);
      enabled = false;
    } finally {
      canvas.style.visibility = "visible";
    }
  }

  function setEnabled(value) {
    enabled = value;
    if (!enabled) clear();
    chrome.runtime.sendMessage({type: "cv:state", enabled}).catch(() => {});
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type === "cv:result") {
      waiting = false;
      clearTimeout(waitTimer);
      draw(message.payload);
    } else if (message?.type === "cv:toggle") {
      setEnabled(!enabled);
      sendResponse({enabled});
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") clear();
  });
  window.addEventListener("resize", () => { if (latest) draw(latest); });

  chrome.runtime.sendMessage({type: "cv:settings"}).then(s => {
    setEnabled(Boolean(globalThis.__cvForceOn || s?.autoStart));
  }).catch(() => {});
  setInterval(tick, INTERVAL_MS);
}
