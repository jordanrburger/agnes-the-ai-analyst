const MAX_ITEMS = 100;
const MAX_VALUE = 16384;

function snapshot() {
  const items = {};
  try {
    for (let index = 0; index < localStorage.length && Object.keys(items).length < MAX_ITEMS; index += 1) {
      const key = localStorage.key(index);
      const value = localStorage.getItem(key);
      if (key && value !== null && value.length <= MAX_VALUE) items[key] = value;
    }
  } catch {}
  return items;
}

function apply(items) {
  try {
    for (const [key, value] of Object.entries(items || {})) {
      if (typeof value === "string" && localStorage.getItem(key) === null) localStorage.setItem(key, value);
    }
  } catch {}
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message?.type === "agnes-store-dump") sendResponse({ origin: location.origin, local: snapshot() });
  return false;
});

(async () => {
  try {
    const answer = await chrome.runtime.sendMessage({ type: "agnes-store-local", origin: location.origin });
    apply(answer?.items);
  } catch {}
})();

function remember() {
  try {
    chrome.runtime.sendMessage({ type: "agnes-store-snapshot", origin: location.origin, local: snapshot() });
  } catch {}
}

window.addEventListener("load", () => setTimeout(remember, 2000));
window.addEventListener("pagehide", remember);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") remember();
});
