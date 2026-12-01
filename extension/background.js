const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1"]);

chrome.action.onClicked.addListener(async tab => {
  if (!tab.id) return;
  try {
    if (LOCAL_HOSTS.has(new URL(tab.url).hostname)) {
      console.warn("Attach from the board tab, not the localhost reader tab.");
      return;
    }
  } catch {
    return;
  }
  await chrome.storage.session.set({attachedTabId: tab.id});
  try {
    await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ["overlay.js"]});
    await chrome.tabs.sendMessage(tab.id, {type: "chess-reader:attached"});
  } catch (error) {
    await chrome.storage.session.remove("attachedTabId");
    console.warn("Could not attach the move overlay to this tab:", error);
  }
});

chrome.runtime.onMessage.addListener((message, sender) => {
  if (message?.type !== "chess-reader:update" || !sender.tab?.url) return;
  let host;
  try {
    host = new URL(sender.tab.url).hostname;
  } catch {
    return;
  }
  if (!LOCAL_HOSTS.has(host) || message.payload?.displaySurface !== "browser") return;
  chrome.storage.session.get("attachedTabId").then(({attachedTabId}) => {
    if (!attachedTabId) return;
    chrome.tabs.get(attachedTabId).then(tab => {
      if (!tab.active || tab.discarded) return;
      chrome.tabs.sendMessage(attachedTabId, {
        type: "chess-reader:draw",
        payload: message.payload
      }).catch(() => {});
    }).catch(() => {});
  });
});

chrome.tabs.onRemoved.addListener(tabId => {
  chrome.storage.session.get("attachedTabId").then(({attachedTabId}) => {
    if (attachedTabId === tabId) chrome.storage.session.remove("attachedTabId");
  });
});

chrome.runtime.onInstalled.addListener(async () => {
  const tabs = await chrome.tabs.query({});
  for (const tab of tabs) {
    if (!tab.id || !tab.url) continue;
    try {
      const {hostname} = new URL(tab.url);
      if (LOCAL_HOSTS.has(hostname)) {
        await chrome.scripting.executeScript({
          target: {tabId: tab.id},
          files: ["bridge.js"]
        });
      }
    } catch {
      // Some browser-internal tabs do not permit script injection.
    }
  }
});
