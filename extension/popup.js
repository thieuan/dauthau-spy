const syncBtn = document.getElementById("syncBtn");
const statusEl = document.getElementById("status");
const serverInput = document.getElementById("serverUrl");
const applyRulesInput = document.getElementById("applyRules");
const openAppLink = document.getElementById("openApp");

function setStatus(text, kind) {
  statusEl.textContent = text;
  statusEl.className = `status ${kind}`;
}

function getBaseUrl() {
  const raw = (serverInput.value || "http://127.0.0.1:8765").trim().replace(/\/+$/, "");
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(raw)) {
    throw new Error("Chỉ cho phép gửi về địa chỉ local (http://127.0.0.1 hoặc http://localhost).");
  }
  return raw;
}

serverInput.addEventListener("input", () => {
  try {
    openAppLink.href = `${getBaseUrl()}/?tab=results`;
  } catch {
    // ignore while typing
  }
});

syncBtn.addEventListener("click", async () => {
  syncBtn.disabled = true;
  setStatus("Đang đọc danh sách trên trang...", "info");

  try {
    const baseUrl = getBaseUrl();
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url || !tab.url.startsWith("https://muasamcong.mof.gov.vn/")) {
      setStatus("Vui lòng mở trang tìm kiếm trên muasamcong.mof.gov.vn trước khi bấm đồng bộ.", "err");
      return;
    }

    let extracted;
    try {
      const results = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ["content.js"],
      });
      extracted = results && results[0] ? results[0].result : null;
    } catch (scriptErr) {
      setStatus(`Không đọc được nội dung tab hiện tại (${scriptErr.message}).`, "err");
      return;
    }

    if (!extracted || !extracted.ok) {
      setStatus("Không đọc được nội dung trang muasamcong.mof.gov.vn.", "err");
      return;
    }

    if (!extracted.items || extracted.items.length === 0) {
      setStatus("Không thấy danh sách TBMT/KHLCNT nào trên trang hiện tại.", "err");
      return;
    }

    setStatus(`Đã đọc ${extracted.items.length} tin. Đang gửi về Đấu Thầu Spy...`, "info");

    let resp;
    try {
      resp = await fetch(`${baseUrl}/api/ingest`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          items: extracted.items,
          apply_rules: applyRulesInput.checked,
        }),
      });
    } catch (netErr) {
      setStatus(
        `Không kết nối được server Đấu Thầu Spy tại ${baseUrl} (${netErr.message}). Hãy kiểm tra app đang chạy (start-app.bat).`,
        "err"
      );
      return;
    }

    if (!resp.ok) {
      const errText = await resp.text();
      setStatus(`App local trả lỗi (${resp.status}): ${errText.slice(0, 120)}`, "err");
      return;
    }

    const data = await resp.json();
    setStatus(data.message || "Đồng bộ thành công!", "ok");
  } catch (err) {
    setStatus(`Lỗi: ${err.message}`, "err");
  } finally {
    syncBtn.disabled = false;
  }
});
