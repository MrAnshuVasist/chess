const DEFAULTS = {server: "http://localhost:8000", token: "", side: "bottom", autoStart: true};
const $ = id => document.getElementById(id);

chrome.storage.local.get(DEFAULTS).then(s => {
  $("server").value = s.server;
  $("token").value = s.token;
  $("side").value = s.side;
  $("autoStart").checked = s.autoStart;
});

$("save").addEventListener("click", async () => {
  const message = $("message");
  let server;
  try {
    server = new URL($("server").value.trim() || DEFAULTS.server).origin;
  } catch {
    message.textContent = "Enter a full address such as https://chess.example.com.";
    return;
  }
  const token = $("token").value.trim();
  await chrome.storage.local.set({
    server, token, side: $("side").value, autoStart: $("autoStart").checked
  });
  $("server").value = server;
  message.textContent = "Saved. Testing the connection...";
  try {
    const headers = {"X-Requested-With": "ChessBoardReader"};
    if (token) headers.Authorization = `Bearer ${token}`;
    const response = await fetch(`${server}/api/status`, {headers, credentials: "omit"});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    message.textContent = `Connected. ${data.engine || ""} Reload your chess tab to start.`;
  } catch (error) {
    message.textContent = `Saved, but the server did not answer: ${error.message || error}`;
  }
});
