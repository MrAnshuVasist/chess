if (!globalThis.__chessReaderOverlayInstalled) {
  globalThis.__chessReaderOverlayInstalled = true;
  const canvas = document.createElement("canvas");
  Object.assign(canvas.style, {
    position: "fixed",
    inset: "0",
    width: "100vw",
    height: "100vh",
    zIndex: "2147483647",
    pointerEvents: "none"
  });
  (document.documentElement || document).appendChild(canvas);
  let latest = null;
  let hideTimer = null;

  function clear() {
    const context = canvas.getContext("2d");
    context.clearRect(0, 0, canvas.width, canvas.height);
    latest = null;
  }

  function draw(payload) {
    clearTimeout(hideTimer);
    latest = payload;
    if (document.visibilityState !== "visible" || payload.displaySurface !== "browser"
        || !payload.board || !payload.arrow || !payload.frame?.w || !payload.frame?.h) {
      clear();
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(innerWidth * dpr);
    canvas.height = Math.round(innerHeight * dpr);
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, innerWidth, innerHeight);
    const sx = innerWidth / payload.frame.w;
    const sy = innerHeight / payload.frame.h;
    const b = payload.board;
    const x = b.x * sx, y = b.y * sy, w = b.w * sx, h = b.h * sy;
    const [x1, y1, x2, y2] = payload.arrow.map((n, i) => n * (i % 2 ? sy : sx));
    const size = Math.max(3, Math.min(w, h) / 80);

    c.fillStyle = "rgba(250, 204, 21, .42)";
    for (const [px, py] of [[x1, y1], [x2, y2]]) {
      c.fillRect(px - w / 16, py - h / 16, w / 8, h / 8);
    }
    c.strokeStyle = "rgba(34, 197, 94, .9)";
    c.lineWidth = size;
    c.strokeRect(x, y, w, h);
    c.strokeStyle = "rgba(22, 200, 60, .92)";
    c.fillStyle = c.strokeStyle;
    c.lineWidth = size * 1.7;
    c.lineCap = "round";
    c.beginPath();
    c.moveTo(x1, y1);
    c.lineTo(x2, y2);
    c.stroke();
    const angle = Math.atan2(y2 - y1, x2 - x1);
    c.beginPath();
    c.moveTo(x2, y2);
    c.lineTo(x2 - size * 5 * Math.cos(angle - .45), y2 - size * 5 * Math.sin(angle - .45));
    c.lineTo(x2 - size * 5 * Math.cos(angle + .45), y2 - size * 5 * Math.sin(angle + .45));
    c.closePath();
    c.fill();
    if (payload.label) {
      c.font = "600 14px system-ui, sans-serif";
      const text = payload.label;
      const tw = c.measureText(text).width;
      c.fillStyle = "rgba(0, 0, 0, .75)";
      c.fillRect(x, Math.max(0, y - 28), tw + 16, 24);
      c.fillStyle = "white";
      c.fillText(text, x + 8, Math.max(17, y - 11));
    }
    hideTimer = setTimeout(clear, 2500);
  }

  chrome.runtime.onMessage.addListener(message => {
    if (message?.type === "chess-reader:draw") draw(message.payload);
    if (message?.type === "chess-reader:attached") {
      canvas.title = "Chess Board Reader overlay attached to this tab";
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") clear();
    else if (latest) draw(latest);
  });
  window.addEventListener("resize", () => {
    if (latest) draw(latest);
  });
}
