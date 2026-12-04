// Captures the visible chess tab, asks the ChessVision server for the best move, and sends the
// result back to the tab's overlay. The overlay script drives the timing, which keeps this
// service worker awake only while a tab with hints turned on is visible.
const DEFAULTS = {server: "http://localhost:8000", token: "", side: "bottom", autoStart: true};
const MAX_SIDE = 1600;                 // downscale before upload: faster on small servers

async function settings() {
  return chrome.storage.local.get(DEFAULTS);
}

function headers(token) {
  const result = {"X-Requested-With": "ChessBoardReader"};
  if (token) result.Authorization = `Bearer ${token}`;
  return result;
}

async function shrink(dataUrl) {
  const bitmap = await createImageBitmap(await (await fetch(dataUrl)).blob());
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const w = Math.max(1, Math.round(bitmap.width * scale));
  const h = Math.max(1, Math.round(bitmap.height * scale));
  const canvas = new OffscreenCanvas(w, h);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, w, h);
  bitmap.close();
  return {w, h, blob: await canvas.convertToBlob({type: "image/jpeg", quality: 0.85})};
}

async function analyze(tabId, dataUrl) {
  let payload;
  try {
    const s = await settings();
    const frame = await shrink(dataUrl);
    const url = new URL("/api/analyze", s.server);
    url.search = new URLSearchParams({side: s.side, orient: "auto", castling: "1"}).toString();
    const response = await fetch(url, {
      method: "POST", body: frame.blob, headers: headers(s.token), credentials: "omit"
    });
    const data = await response.json().catch(() => ({error: `HTTP ${response.status}`}));
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    payload = {
      frame: {w: frame.w, h: frame.h},
      board: data.found ? data.board : null,
      arrow: data.found ? data.arrow : null,
      label: data.best ? `${data.best.san}  (${data.best.eval})` : (data.status || "")
    };
  } catch (error) {
    payload = {frame: null, label: `ChessVision: ${error.message || error}`};
  }
  chrome.tabs.sendMessage(tabId, {type: "cv:result", payload}).catch(() => {});
}

function setBadge(tabId, enabled) {
  chrome.action.setBadgeText({tabId, text: enabled ? "ON" : ""}).catch(() => {});
  chrome.action.setBadgeBackgroundColor({tabId, color: "#16a34a"}).catch(() => {});
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const tab = sender.tab;
  if (!tab?.id) return;
  if (message?.type === "cv:state") {
    setBadge(tab.id, message.enabled);
    return;
  }
  if (message?.type === "cv:settings") {
    settings().then(sendResponse);
    return true;
  }
  if (message?.type !== "cv:capture") return;
  chrome.tabs.captureVisibleTab(tab.windowId, {format: "jpeg", quality: 85})
    .then(dataUrl => {
      sendResponse({ok: true});          // the overlay can show itself again right away
      analyze(tab.id, dataUrl);
    })
    .catch(error => sendResponse({ok: false, error: String(error.message || error)}));
  return true;
});

chrome.action.onClicked.addListener(async tab => {
  if (!tab.id) return;
  try {
    const reply = await chrome.tabs.sendMessage(tab.id, {type: "cv:toggle"});
    setBadge(tab.id, reply?.enabled);
  } catch {
    // No overlay in this tab yet (not chess.com or lichess): add it, turned on.
    try {
      await chrome.scripting.executeScript({
        target: {tabId: tab.id}, func: () => { globalThis.__cvForceOn = true; }
      });
      await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ["overlay.js"]});
    } catch (error) {
      console.warn("ChessVision hints cannot run on this page:", error);
    }
  }
});
