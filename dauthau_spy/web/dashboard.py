"""Dashboard aggregation builder for STEM classification and E-HSMT requirements."""

from __future__ import annotations

from dauthau_spy.db import Database
from dauthau_spy.models import SOURCE_META, SourceId
from dauthau_spy.muasamcong.normalize import CATEGORY_LABELS, classify_tender, format_vnd


def _normalize_province(name: str) -> str:
    cleaned = name.strip()
    if cleaned in ("TP. Hồ Chí Minh", "Thành phố Hồ Chí Minh"):
        return "TP. Hồ Chí Minh"
    return cleaned or "(Chưa rõ)"


def _top_list(counts: dict[str, int], limit: int = 8) -> list[dict[str, object]]:
    items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    max_val = items[0][1] if items else 1
    return [{"label": k, "count": v, "pct": round(v * 100 / max_val, 1)} for k, v in items]


def build_dashboard_context(
    db: Database,
    *,
    category: str = "",
    invest_field: str = "",
    prov: str = "",
    only_hsmt: str = "",
    q: str = "",
) -> dict[str, object]:
    """Build template context for GET /dashboard; all aggregations reflect active filters."""
    tenders = db.list_tenders(source=SourceId.MUASAMCONG.value, limit=5000)
    reqs_map = db.list_all_requirements()
    docs_map = db.list_all_documents_grouped()

    all_provs_set: set[str] = set()
    rows: list[dict[str, object]] = []
    cat_counts: dict[str, dict[str, object]] = {}
    field_counts: dict[str, int] = {}
    form_counts: dict[str, int] = {}
    prov_counts: dict[str, int] = {}

    total_price_vnd = 0.0
    price_count = 0
    hsmt_ok_count = 0
    total_docs = 0
    bidders_sum = 0
    bidders_cnt = 0
    rev_values: list[float] = []
    tax_req_cnt = 0
    prod_req_cnt = 0
    personnel_req_cnt = 0
    history_req_cnt = 0
    sim_contract_cnt = 0
    eval_tech_counts: dict[str, int] = {}
    eval_fin_counts: dict[str, int] = {}

    needle = q.strip().lower()
    has_active_filter = bool(category or invest_field or prov or only_hsmt == "1" or needle)

    for t in tenders:
        req = reqs_map.get(t.id)
        docs = docs_map.get(t.id, [])
        cat_key = req.category if req and req.category else classify_tender(t.title, t.invest_field)
        cat_label = CATEGORY_LABELS.get(cat_key, cat_key)
        prov_label = _normalize_province(t.prov_name.split(";")[0] if t.prov_name else "")
        has_hsmt = bool(req and req.hsmt_status == "ok")

        # Keep full province list available in the filter dropdown regardless of active filter
        all_provs_set.add(prov_label)

        # Apply filters BEFORE aggregating KPIs, breakdowns, and requirements matrix
        if category and cat_key != category:
            continue
        if invest_field and t.invest_field != invest_field:
            continue
        if prov and prov_label != prov:
            continue
        if only_hsmt == "1" and not has_hsmt:
            continue
        if needle:
            hay = f"{t.external_id} {t.title} {t.buyer} {t.plan_no} {prov_label}".lower()
            if needle not in hay:
                continue

        cat_bucket = cat_counts.setdefault(
            cat_key,
            {"key": cat_key, "label": cat_label, "count": 0, "total_price": 0.0, "hsmt_ok": 0},
        )
        cat_bucket["count"] = int(cat_bucket["count"]) + 1  # type: ignore[arg-type]

        f_key = t.invest_field or "(Trống)"
        field_counts[f_key] = field_counts.get(f_key, 0) + 1
        bf_key = t.bid_form or "(Trống)"
        form_counts[bf_key] = form_counts.get(bf_key, 0) + 1
        prov_counts[prov_label] = prov_counts.get(prov_label, 0) + 1

        bid_price = req.bid_price if req else 0.0
        if bid_price > 0:
            total_price_vnd += bid_price
            price_count += 1
            cat_bucket["total_price"] = float(cat_bucket["total_price"]) + bid_price  # type: ignore[arg-type]

        if has_hsmt and req is not None:
            hsmt_ok_count += 1
            cat_bucket["hsmt_ok"] = int(cat_bucket["hsmt_ok"]) + 1  # type: ignore[arg-type]
            if req.tax_obligations_req:
                tax_req_cnt += 1
            if req.production_capacity_req:
                prod_req_cnt += 1
            if req.personnel_req:
                personnel_req_cnt += 1
            if req.history_contract_year > 0:
                history_req_cnt += 1
            if req.similar_contract_value or req.similar_contract_desc:
                sim_contract_cnt += 1
            if req.min_revenue_vnd > 0:
                rev_values.append(req.min_revenue_vnd)
            if req.eval_technical:
                eval_tech_counts[req.eval_technical] = eval_tech_counts.get(req.eval_technical, 0) + 1
            if req.eval_financial:
                eval_fin_counts[req.eval_financial] = eval_fin_counts.get(req.eval_financial, 0) + 1

        if req and req.num_bidder_join > 0:
            bidders_sum += req.num_bidder_join
            bidders_cnt += 1
        total_docs += len(docs)

        rows.append(
            {
                "tender": t,
                "req": req,
                "docs": docs,
                "cat_key": cat_key,
                "cat_label": cat_label,
                "prov_label": prov_label,
                "has_hsmt": has_hsmt,
                "price_label": format_vnd(bid_price) if bid_price > 0 else (t.price or "—"),
                "min_rev_label": (
                    format_vnd(req.min_revenue_vnd) if req and req.min_revenue_vnd > 0 else ""
                ),
            }
        )

    rows_with_hsmt = sorted(
        [r for r in rows if r["has_hsmt"]],
        key=lambda x: x["tender"].published_at,  # type: ignore[union-attr]
        reverse=True,
    )
    rows_without_hsmt = sorted(
        [r for r in rows if not r["has_hsmt"]],
        key=lambda x: x["tender"].published_at,  # type: ignore[union-attr]
        reverse=True,
    )
    visible_rows = rows_with_hsmt + rows_without_hsmt

    filtered_total = len(visible_rows) or 1
    cat_list = sorted(cat_counts.values(), key=lambda x: int(x["count"]), reverse=True)  # type: ignore[arg-type]
    for c in cat_list:
        c["pct"] = round(int(c["count"]) * 100 / filtered_total, 1)  # type: ignore[arg-type]
        c["price_label"] = format_vnd(float(c["total_price"])) or "—"  # type: ignore[arg-type]

    hsmt_denom = hsmt_ok_count or 1
    avg_bidders = round(bidders_sum / bidders_cnt, 1) if bidders_cnt else 0
    avg_min_rev = (sum(rev_values) / len(rev_values)) if rev_values else 0.0

    req_matrix = [
        {
            "label": "Thực hiện nghĩa vụ thuế & kê khai",
            "count": tax_req_cnt,
            "pct": round(tax_req_cnt * 100 / hsmt_denom, 1),
            "note": "Tờ khai thuế / xác nhận không nợ thuế trên e-GP",
        },
        {
            "label": "Lịch sử không hoàn thành hợp đồng",
            "count": history_req_cnt,
            "pct": round(history_req_cnt * 100 / hsmt_denom, 1),
            "note": "Không bị chấm dứt HĐ do lỗi nhà thầu (thường 3 năm gần nhất)",
        },
        {
            "label": "Hợp đồng tương tự (kinh nghiệm)",
            "count": sim_contract_cnt,
            "pct": round(sim_contract_cnt * 100 / hsmt_denom, 1),
            "note": "HĐ đã hoàn thành cùng tính chất thiết bị / dịch vụ giáo dục STEM",
        },
        {
            "label": "Doanh thu bình quân năm tối thiểu",
            "count": len(rev_values),
            "pct": round(len(rev_values) * 100 / hsmt_denom, 1),
            "note": f"TB {format_vnd(avg_min_rev)}/năm" if avg_min_rev > 0 else "Kiểm tra BCTC 3 năm",
        },
        {
            "label": "Năng lực sản xuất / cung ứng",
            "count": prod_req_cnt,
            "pct": round(prod_req_cnt * 100 / hsmt_denom, 1),
            "note": "Áp dụng nhiều cho gói mua sắm thiết bị (HH)",
        },
        {
            "label": "Nhân sự chủ chốt",
            "count": personnel_req_cnt,
            "pct": round(personnel_req_cnt * 100 / hsmt_denom, 1),
            "note": "Bằng cấp, chứng chỉ chuyên môn, hợp đồng lao động",
        },
    ]

    return {
        "source_meta": SOURCE_META[SourceId.MUASAMCONG],
        "stats": db.count_stats(),
        "has_active_filter": has_active_filter,
        "total_all_tenders": len(tenders),
        "kpis": {
            "total_tenders": len(visible_rows),
            "total_price_label": format_vnd(total_price_vnd) or "—",
            "price_count": price_count,
            "hsmt_ok_count": hsmt_ok_count,
            "total_docs": total_docs,
            "avg_bidders": avg_bidders,
            "avg_min_rev_label": format_vnd(avg_min_rev) or "—",
            "personnel_req_cnt": personnel_req_cnt,
        },
        "cat_list": cat_list,
        "field_list": _top_list(field_counts, 6),
        "form_list": _top_list(form_counts, 6),
        "prov_list": _top_list(prov_counts, 8),
        "eval_tech_list": _top_list(eval_tech_counts, 5),
        "eval_fin_list": _top_list(eval_fin_counts, 5),
        "req_matrix": req_matrix,
        "rows": visible_rows,
        "total_filtered": len(visible_rows),
        "filters": {
            "category": category,
            "invest_field": invest_field,
            "prov": prov,
            "only_hsmt": only_hsmt,
            "q": q,
        },
        "category_labels": CATEGORY_LABELS,
        "all_provs": sorted(all_provs_set),
    }
