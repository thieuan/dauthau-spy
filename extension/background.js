/* MV3 background service worker: performs localhost /api/ingest fetch under chrome-extension:// origin. */

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== "PASSIVE_INGEST") {
    return false;
  }

  const base = String(msg.base || "http://127.0.0.1:8765").trim().replace(/\/+$/, "");
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(base)) {
    sendResponse({ ok: false, error: "Invalid local URL" });
    return false;
  }

  fetch(`${base}/api/ingest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      items: Array.isArray(msg.items) ? msg.items : [],
      apply_rules: Boolean(msg.applyRules),
    }),
  })
    .then((resp) => sendResponse({ ok: resp.ok, status: resp.status }))
    .catch((err) => sendResponse({ ok: false, error: String(err) }));

  return true; // keep message channel open for async sendResponse
});
