/* Content script for muasamcong.mof.gov.vn — reads ONLY currently visible search cards when triggered by user. */

(function () {
  function cleanText(el) {
    return el ? el.textContent.replace(/\s+/g, " ").trim() : "";
  }

  function extractFieldByLabel(container, labels) {
    const headings = container.querySelectorAll("h6, p, div, span");
    for (const el of headings) {
      const text = cleanText(el);
      if (!text || text.length > 300) continue;
      for (const label of labels) {
        const idx = text.toLowerCase().indexOf(label.toLowerCase());
        if (idx !== -1) {
          const span = el.querySelector("span");
          if (span && cleanText(span)) {
            return cleanText(span);
          }
          const parts = text.split(":");
          if (parts.length >= 2) {
            return parts.slice(1).join(":").trim();
          }
        }
      }
    }
    return "";
  }

  function extractVisibleItems() {
    const cards = document.querySelectorAll(".content__body__left__item");
    const items = [];
    const seen = new Set();

    for (const card of cards) {
      const titleEl = card.querySelector(
        "h5.content__body__left__item__infor__contract__name, h5"
      );
      const title = cleanText(titleEl);
      if (!title) continue;

      const linkEl = titleEl ? titleEl.closest("a") : card.querySelector("a[href]");
      let url = "";
      if (linkEl && linkEl.getAttribute("href")) {
        try {
          url = new URL(linkEl.getAttribute("href"), window.location.origin).href;
        } catch {
          url = "";
        }
      }

      const codeText = cleanText(card.querySelector(".content__body__left__item__infor__code"));
      let externalId = "";
      if (codeText.includes(":")) {
        externalId = codeText.split(":").slice(1).join(":").trim();
      } else {
        externalId = codeText;
      }

      const lowerCode = codeText.toLowerCase();
      const noticeType =
        lowerCode.includes("khlcnt") || lowerCode.includes("kế hoạch") ? "KHLCNT" : "TBMT";

      const buyer = extractFieldByLabel(card, ["Bên mời thầu", "Chủ đầu tư"]);
      const publishedAt = extractFieldByLabel(card, [
        "Ngày đăng tải thông báo",
        "Thời gian sửa TBMT",
        "Ngày đăng tải",
      ]);
      const closingAt = extractFieldByLabel(card, [
        "Thời điểm đóng thầu",
        "Hạn đóng thầu",
        "Ngày đóng thầu",
      ]);
      const price = extractFieldByLabel(card, [
        "Giá gói thầu",
        "Tổng mức đầu tư",
        "Dự toán",
      ]);

      const key = `${externalId}|${title}`;
      if (seen.has(key)) continue;
      seen.add(key);

      items.push({
        external_id: externalId,
        title,
        url,
        notice_type: noticeType,
        buyer,
        price,
        published_at: publishedAt,
        closing_at: closingAt,
      });
    }

    return items;
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "EXTRACT_MUASAMCONG") {
      try {
        const items = extractVisibleItems();
        sendResponse({ ok: true, items, pageUrl: window.location.href });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    }
    return false;
  });
})();
