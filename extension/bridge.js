if (!globalThis.__chessReaderBridgeInstalled) {
  globalThis.__chessReaderBridgeInstalled = true;
  window.addEventListener("message", event => {
    if (event.source !== window || event.origin !== location.origin) return;
    if (event.data?.type !== "chess-board-reader:update") return;
    chrome.runtime.sendMessage({
      type: "chess-reader:update",
      payload: event.data
    });
  });
}
