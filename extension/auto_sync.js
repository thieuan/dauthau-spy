/* Passive observer: ONLY runs when user explicitly enables 'autoSync' in popup.
 * Never clicks, navigates, or bypasses any verification; only syncs visible cards
 * after the user themselves searches or changes pages on muasamcong.mof.gov.vn.
 */
(() => {
  let timer = null;
  let lastSignature = "";

  function cleanText(el) {
    return el ? el.textContent.replace(/\s+/g, " ").trim() : "";
  }

  function extractH6ByLabel(container, labels) {
    for (const h6 of container.querySelectorAll("h6")) {
      const full = cleanText(h6);
      if (!full) continue;
      const lower = full.toLowerCase();
      for (const label of labels) {
        if (lower.includes(label.toLowerCase())) {
          const span = h6.querySelector("span");
          if (span && cleanText(span)) return cleanText(span);
          const idx = full.indexOf(":");
          if (idx !== -1) return full.slice(idx + 1).trim();
        }
      }
    }
    return "";
  }

  function extractRightBlockDate(card, labelText) {
    for (const p of card.querySelectorAll(".content__body__right__item__infor__contract p")) {
      if (cleanText(p).toLowerCase().includes(labelText.toLowerCase())) {
        const vals = [];
        let sib = p.nextElementSibling;
        while (sib && sib.tagName === "H5" && vals.length < 2) {
          const v = cleanText(sib);
          if (v) vals.push(v);
          sib = sib.nextElementSibling;
        }
        if (vals.length === 2 && /^\d{1,2}:\d{2}$/.test(vals[0])) {
          return `${vals[1]} ${vals[0]}`;
        }
        return vals.join(" ");
      }
    }
    return "";
  }

  function collectVisibleCards() {
    const cards = document.querySelectorAll(".content__body__left__item");
    const items = [];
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
      const externalId = codeText.includes(":")
        ? codeText.split(":").slice(1).join(":").trim()
        : codeText;
      const noticeType =
        codeText.toLowerCase().includes("khlcnt") || codeText.toLowerCase().includes("kế hoạch")
          ? "KHLCNT"
          : "TBMT";

      items.push({
        external_id: externalId,
        title,
        url,
        notice_type: noticeType,
        buyer: extractH6ByLabel(card, ["Bên mời thầu", "Chủ đầu tư"]),
        location: extractH6ByLabel(card, ["Địa điểm"]).replace(/;\s*$/, ""),
        field_name: extractH6ByLabel(card, ["Lĩnh vực"]),
        published_at: extractH6ByLabel(card, [
          "Ngày đăng tải thông báo",
          "Ngày đăng tải KQLCNT",
          "Thời gian sửa TBMT",
          "Ngày đăng tải",
        ]),
        closing_at: extractRightBlockDate(card, "Thời điểm đóng thầu"),
        price: "",
      });
    }
    return items;
  }

  function tryPassiveSync() {
    chrome.storage.local.get(
      { autoSync: false, serverUrl: "http://127.0.0.1:8765", applyRules: false },
      async (cfg) => {
        if (!cfg.autoSync) return;
        const base = (cfg.serverUrl || "http://127.0.0.1:8765").trim().replace(/\/+$/, "");
        if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(base)) return;

        const items = collectVisibleCards();
        if (!items.length) return;
        const sig = items.map((i) => `${i.external_id}:${i.title}`).join("|");
        if (sig === lastSignature) return;
        lastSignature = sig;

        try {
          await fetch(`${base}/api/ingest`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items, apply_rules: Boolean(cfg.applyRules) }),
          });
        } catch {
          // Local app may not be running; ignore silently in passive mode
        }
      }
    );
  }

  const observer = new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(tryPassiveSync, 1800);
  });

  observer.observe(document.body, { childList: true, subtree: true });
})();
