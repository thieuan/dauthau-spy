/* Injected on-demand via chrome.scripting.executeScript when user clicks Sync in popup.
 * Extracts list cards (.content__body__left__item) or detail page (.infomation__content),
 * including location (Địa điểm) and field_name (Lĩnh vực) for Match Score.
 */
(() => {
  function cleanText(el) {
    return el ? el.textContent.replace(/\s+/g, " ").trim() : "";
  }

  function extractH6ByLabel(container, labels) {
    const h6s = container.querySelectorAll("h6");
    for (const h6 of h6s) {
      const full = cleanText(h6);
      if (!full) continue;
      const lower = full.toLowerCase();
      for (const label of labels) {
        if (lower.includes(label.toLowerCase())) {
          const span = h6.querySelector("span");
          if (span && cleanText(span)) {
            return cleanText(span);
          }
          const idx = full.indexOf(":");
          if (idx !== -1) {
            return full.slice(idx + 1).trim();
          }
        }
      }
    }
    return "";
  }

  function extractRightBlockDate(card, labelText) {
    const rightBlocks = card.querySelectorAll(".content__body__right__item__infor__contract p");
    for (const p of rightBlocks) {
      if (cleanText(p).toLowerCase().includes(labelText.toLowerCase())) {
        const vals = [];
        let sib = p.nextElementSibling;
        while (sib && sib.tagName === "H5" && vals.length < 2) {
          const v = cleanText(sib);
          if (v) vals.push(v);
          sib = sib.nextElementSibling;
        }
        if (vals.length === 2) {
          if (/^\d{1,2}:\d{2}$/.test(vals[0]) && /^\d{1,2}\/\d{1,2}\/\d{4}$/.test(vals[1])) {
            return `${vals[1]} ${vals[0]}`;
          }
          return vals.join(" ");
        }
        if (vals.length === 1) {
          return vals[0];
        }
      }
    }
    return "";
  }

  function extractRightBlockValue(card, labels) {
    const ps = card.querySelectorAll(".content__body__right__item__infor__contract p");
    for (const p of ps) {
      const pText = cleanText(p).toLowerCase();
      for (const label of labels) {
        if (pText.includes(label.toLowerCase())) {
          const next = p.nextElementSibling;
          if (next && next.tagName === "H5") {
            const v = cleanText(next);
            if (v) return v;
          }
        }
      }
    }
    return "";
  }

  function extractListPageItems() {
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
      const externalId = codeText.includes(":")
        ? codeText.split(":").slice(1).join(":").trim()
        : codeText;

      const lowerCode = codeText.toLowerCase();
      const noticeType =
        lowerCode.includes("khlcnt") || lowerCode.includes("kế hoạch") ? "KHLCNT" : "TBMT";

      const buyer = extractH6ByLabel(card, ["Bên mời thầu", "Chủ đầu tư"]);
      const location = extractH6ByLabel(card, ["Địa điểm"]).replace(/;\s*$/, "");
      const fieldName = extractH6ByLabel(card, ["Lĩnh vực"]);
      const publishedAt = extractH6ByLabel(card, [
        "Ngày đăng tải thông báo",
        "Ngày đăng tải KQLCNT",
        "Thời gian sửa TBMT",
        "Ngày đăng tải",
      ]);
      const closingAt =
        extractRightBlockDate(card, "Thời điểm đóng thầu") ||
        extractH6ByLabel(card, ["Thời điểm đóng thầu", "Hạn đóng thầu"]);
      const price =
        extractRightBlockValue(card, ["Giá gói thầu", "Giá trúng thầu", "Tổng mức đầu tư"]) ||
        extractH6ByLabel(card, ["Giá gói thầu", "Tổng mức đầu tư", "Dự toán"]);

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
        location,
        field_name: fieldName,
        published_at: publishedAt,
        closing_at: closingAt,
      });
    }

    return items;
  }

  function extractDetailPageItem() {
    const rows = document.querySelectorAll(".infomation__content, .information__content");
    if (!rows.length) return [];

    const fields = [];
    for (const row of rows) {
      const labelEl = row.querySelector(".infomation__content__title, .information__content__title");
      if (!labelEl) continue;
      const label = cleanText(labelEl).toLowerCase();
      const valueEl = labelEl.nextElementSibling;
      const value = cleanText(valueEl);
      if (label && value) {
        fields.push({ label, value });
      }
    }

    function pick(patterns) {
      for (const pat of patterns) {
        const lowerPat = pat.toLowerCase();
        for (const f of fields) {
          if (f.label.includes(lowerPat) && f.value && f.value !== "-") {
            return f.value;
          }
        }
      }
      return "";
    }

    const params = new URLSearchParams(window.location.search);
    const externalId =
      pick(["mã tbmt", "mã khlcnt", "mã hsyc", "mã kế hoạch"]) ||
      params.get("notifyNo") ||
      params.get("planNo") ||
      "";
    const title = pick([
      "tên gói thầu",
      "tên kế hoạch lựa chọn nhà thầu",
      "tên dự án",
    ]);
    if (!title && !externalId) return [];

    const noticeType =
      params.get("type") === "es-plan-project-p" ||
      externalId.toUpperCase().startsWith("PL")
        ? "KHLCNT"
        : "TBMT";

    const buyer = pick(["bên mời thầu", "chủ đầu tư"]);
    const location = pick(["địa điểm thực hiện gói thầu", "địa điểm"]);
    const fieldName = pick(["lĩnh vực"]);
    const price = pick([
      "giá gói thầu",
      "dự toán gói thầu",
      "tổng mức đầu tư",
      "giá trúng thầu",
    ]);
    const publishedAt = pick([
      "ngày đăng tải",
      "thời điểm đăng tải",
      "ngày phê duyệt",
    ]);
    const closingAt = pick(["thời điểm đóng thầu", "hạn đóng thầu"]);

    return [
      {
        external_id: externalId,
        title: title || externalId,
        url: window.location.href,
        notice_type: noticeType,
        buyer,
        price,
        location,
        field_name: fieldName,
        published_at: publishedAt,
        closing_at: closingAt,
      },
    ];
  }

  let items = extractListPageItems();
  let mode = "list";
  if (items.length === 0) {
    items = extractDetailPageItem();
    mode = "detail";
  }

  return { ok: true, mode, items, pageUrl: window.location.href };
})();
