"""Detail & E-HSMT requirements crawler/parser for muasamcong.mof.gov.vn."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx

from dauthau_spy.connectors.muasamcong import (
    _MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_SEARCH_ENDPOINT,
    _legacy_ssl_context,
    build_search_payload,
)
from dauthau_spy.db import Database
from dauthau_spy.matcher import normalize_vi
from dauthau_spy.models import NoticeType, TenderDocument, TenderRecord, TenderRequirements

HSMT_DETAIL_PATH = "/o/egp-portal-contractor-selection-v2/services/lcnt_tbmt_hsmt?token=x"
FILE_SHARE_PREFIX = f"{MUASAMCONG_BASE_URL}/api/unau/edocproxy/file/share"

CATEGORY_LABELS: dict[str, str] = {
    "equipment": "Thiết bị & Phòng STEM",
    "teaching": "Tổ chức giảng dạy / Dịch vụ STEM",
    "construction": "Xây dựng & Hạ tầng STEM",
    "consulting": "Tư vấn / Thẩm định",
    "other": "Khác",
}

EVAL_TECH_LABELS: dict[str, str] = {
    "0": "Đạt / Không đạt",
    "1": "Chấm điểm",
}

EVAL_FIN_LABELS: dict[str, str] = {
    "0": "Giá thấp nhất",
    "1": "Giá đánh giá",
    "2": "Kết hợp kỹ thuật & giá",
}


def format_vnd(amount: float | int | None) -> str:
    if not amount or amount <= 0:
        return ""
    val = float(amount)
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:,.2f} tỷ đ".replace(",", "X").replace(".", ",").replace("X", ".")
    if val >= 1_000_000:
        return f"{val / 1_000_000:,.1f} tr đ".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{int(val):,} đ".replace(",", ".")


def classify_tender(title: str, invest_field: str = "") -> str:
    """Classify a STEM tender into a practical bidding category."""
    norm = normalize_vi(title)
    field_up = (invest_field or "").upper()
    if field_up == "XL" or any(k in norm for k in ("xay dung", "thi cong", "cai tao", "sua chua phong")):
        return "construction"
    if field_up == "TV" or any(k in norm for k in ("tham dinh gia", "tu van lap", "tu van giam sat")):
        return "consulting"
    if field_up == "HH" or any(
        k in norm
        for k in (
            "mua sam",
            "thiet bi",
            "trang thiet bi",
            "cung cap lap dat",
            "vat tu",
            "bo kit",
            "robot",
        )
    ):
        # Some PTV packages say "thuê thiết bị" or "tổ chức giáo dục" — keep PTV teaching separate if explicit
        if field_up == "PTV" and any(
            k in norm for k in ("to chuc", "giang day", "chuong trinh", "boi duong")
        ):
            return "teaching"
        return "equipment"
    if field_up == "PTV" or any(
        k in norm for k in ("to chuc", "giang day", "giao duc stem", "dich vu", "boi duong", "tap huan")
    ):
        return "teaching"
    return "other"


def _safe_json_loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _safe_float(val: Any) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, list) and val:
        return _safe_float(val[0])
    if isinstance(val, str):
        cleaned = val.replace(".", "").replace(",", ".").replace("VND", "").replace("đ", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return 0.0
    return 0.0


def _safe_int(val: Any) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _extract_file_refs(
    node: Any,
    *,
    section: str,
    seen_ids: set[str],
    out: list[TenderDocument],
) -> None:
    if not node:
        return
    if isinstance(node, list):
        for item in node:
            _extract_file_refs(item, section=section, seen_ids=seen_ids, out=out)
        return
    if not isinstance(node, dict):
        return

    file_id = str(node.get("fileId") or node.get("publicFileId") or "").strip()
    file_name = str(node.get("fileName") or "").strip()
    if file_id and file_name and file_id not in seen_ids:
        seen_ids.add(file_id)
        out.append(
            TenderDocument(
                name=file_name,
                section=section,
                url=f"{FILE_SHARE_PREFIX}/{file_id}",
                file_id=file_id,
                file_name=file_name,
            )
        )


def parse_hsmt_detail(
    tender: TenderRecord,
    *,
    tbmt_raw: dict[str, Any] | None = None,
    hsmt_data: dict[str, Any] | None = None,
    crawled_at: str = "",
) -> tuple[TenderRequirements, list[TenderDocument]]:
    """Parse structured E-HSMT JSON webforms into TenderRequirements and TenderDocuments."""
    now_iso = crawled_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = tbmt_raw or {}
    hsmt = hsmt_data or {}

    bid_price = _safe_float(raw.get("bidPrice"))
    num_bidder_join = _safe_int(raw.get("numBidderJoin"))
    num_bidder_tech = _safe_int(raw.get("numBidderTech"))
    num_clarify_req = _safe_int(raw.get("numClarifyReq"))
    num_petition = _safe_int(raw.get("numPetition"))

    min_revenue_vnd = 0.0
    revenue_years = 0
    similar_contract_value = ""
    similar_contract_year = 0
    similar_contract_desc = ""
    history_contract_year = 0
    tax_obligations_req = False
    production_capacity_req = False
    personnel_req = False
    personnel_count = 0
    effect_time_days = ""
    bid_guarantee_info = ""
    eval_technical = ""
    eval_financial = ""
    investor_contact = ""

    docs: list[TenderDocument] = []
    seen_file_ids: set[str] = set()
    chapters_summary: list[str] = []

    bidding_dtos = hsmt.get("bidoInvBiddingDTO") or []
    for dto in bidding_dtos:
        if not isinstance(dto, dict):
            continue
        fc = str(dto.get("formCode") or "")
        fv = _safe_json_loads(dto.get("formValue"))
        if fc:
            chapters_summary.append(fc)

        # Extract attached files from known file fields
        for file_key, label in (
            ("fileTech", "Chương V - Yêu cầu kỹ thuật"),
            ("fileName1", "Tiêu chuẩn đánh giá kỹ thuật"),
            ("fileName2", "Tiêu chuẩn đánh giá kỹ thuật"),
            ("fileName", "Tài liệu đánh giá"),
        ):
            _extract_file_refs(fv.get(file_key), section=label, seen_ids=seen_file_ids, out=docs)

        attach_id = str(fv.get("attachFileId") or "").strip()
        attach_name = str(fv.get("attachFileName") or "").strip()
        if attach_id and attach_name and attach_id not in seen_file_ids:
            seen_file_ids.add(attach_id)
            docs.append(
                TenderDocument(
                    name=attach_name,
                    section=f"Đính kèm ({fc})",
                    url=f"{FILE_SHARE_PREFIX}/{attach_id}",
                    file_id=attach_id,
                    file_name=attach_name,
                )
            )
        _extract_file_refs(
            fv.get("attachFiles"),
            section=f"Đính kèm ({fc})",
            seen_ids=seen_file_ids,
            out=docs,
        )

        if fc == "BD_EVAL_CRITERIA":
            avg_rev = fv.get("averageRevenue") or {}
            if isinstance(avg_rev, dict) and avg_rev.get("isChecked"):
                min_revenue_vnd = _safe_float(avg_rev.get("totalRevenueMin"))
                revenue_years = _safe_int(avg_rev.get("revenueYear"))
            ce = fv.get("contractExperience") or {}
            if isinstance(ce, dict) and ce.get("isChecked"):
                similar_contract_value = str(ce.get("contractValue") or "").strip()
                similar_contract_year = _safe_int(ce.get("experienceYear"))
                similar_contract_desc = str(ce.get("similarProperties") or "").strip()
            hc = fv.get("historyContract") or {}
            if isinstance(hc, dict) and hc.get("isChecked"):
                history_contract_year = _safe_int(hc.get("startYear"))
            tax = fv.get("taxObligations") or {}
            if isinstance(tax, dict):
                tax_obligations_req = bool(tax.get("isChecked"))
            prod = fv.get("productionCapacity") or {}
            if isinstance(prod, dict):
                production_capacity_req = bool(prod.get("isChecked"))

        elif fc == "BD_DATA_TABLE":
            eff = fv.get("effectTimeHSDT")
            if eff not in (None, ""):
                effect_time_days = str(eff).strip()
            g_val = fv.get("dataRow18") or fv.get("dataRow19") or fv.get("eGuaranteeRadioValue")
            if isinstance(g_val, dict):
                parts = [
                    str(v).strip()
                    for v in g_val.values()
                    if isinstance(v, (str, int, float)) and str(v).strip()
                ]
                bid_guarantee_info = " | ".join(parts[:3])
            elif g_val not in (None, ""):
                bid_guarantee_info = str(g_val).strip()

            phone = str(fv.get("investorPhoneNo") or fv.get("procuringPhoneNo") or "").strip()
            email = str(fv.get("investorEmail") or fv.get("procuringEmail") or "").strip()
            addr = str(fv.get("investorAddress") or fv.get("procuringEntityAddress") or "").strip()
            investor_contact = " · ".join(p for p in (phone, email, addr) if p)

        elif fc == "BD.CG.02.0095":
            is_p = str(fv.get("isPersonnel") or "0")
            table = fv.get("Table") or []
            personnel_req = is_p == "1" or (isinstance(table, list) and len(table) > 0)
            personnel_count = len(table) if isinstance(table, list) else 0

        elif fc == "BD.CG.02.0104":
            et = str(fv.get("evalTechnical") or "")
            eval_technical = EVAL_TECH_LABELS.get(et, et)

        elif fc == "BD.CG.02.0113":
            ef = str(fv.get("method") or "")
            eval_financial = EVAL_FIN_LABELS.get(ef, ef)

        elif fc == "BD_CONTRACT_CONDITION":
            c_id = str(fv.get("contractFileId") or "").strip()
            c_name = str(fv.get("contractFileName") or "").strip()
            if c_id and c_name and c_id not in seen_file_ids:
                seen_file_ids.add(c_id)
                docs.append(
                    TenderDocument(
                        name=c_name,
                        section="Dự thảo hợp đồng",
                        url=f"{FILE_SHARE_PREFIX}/{c_id}",
                        file_id=c_id,
                        file_name=c_name,
                    )
                )

    offline = hsmt.get("bidInvContractorOfflineDTO") or {}
    if isinstance(offline, dict):
        for id_k, name_k, section in (
            ("decisionFileId", "decisionFileName", "QĐ phê duyệt HSMT"),
            ("fileId", "fileName", "HSMT đầy đủ"),
            ("briefFileId", "briefFileName", "Tóm tắt HSMT"),
            ("otherFileId", "otherFileName", "Tài liệu khác"),
        ):
            fid = str(offline.get(id_k) or "").strip()
            fname = str(offline.get(name_k) or "").strip()
            if fid and fname and fid not in seen_file_ids:
                seen_file_ids.add(fid)
                docs.append(
                    TenderDocument(
                        name=fname,
                        section=section,
                        url=f"{FILE_SHARE_PREFIX}/{fid}",
                        file_id=fid,
                        file_name=fname,
                    )
                )

    hsmt_status = "ok" if bidding_dtos or docs else "empty"
    summary_obj = {
        "chapters": sorted(set(chapters_summary)),
        "doc_count": len(docs),
        "decision_no": str(offline.get("decisionNo") or "").strip() if isinstance(offline, dict) else "",
        "status_for_notify": str(raw.get("statusForNotify") or "").strip(),
        "step_code": str(raw.get("stepCode") or "").strip(),
    }

    req = TenderRequirements(
        tender_id=tender.id,
        category=classify_tender(tender.title, tender.invest_field),
        bid_price=bid_price,
        num_bidder_join=num_bidder_join,
        num_bidder_tech=num_bidder_tech,
        num_clarify_req=num_clarify_req,
        num_petition=num_petition,
        min_revenue_vnd=min_revenue_vnd,
        revenue_years=revenue_years,
        similar_contract_value=similar_contract_value,
        similar_contract_year=similar_contract_year,
        similar_contract_desc=similar_contract_desc,
        history_contract_year=history_contract_year,
        tax_obligations_req=tax_obligations_req,
        production_capacity_req=production_capacity_req,
        personnel_req=personnel_req,
        personnel_count=personnel_count,
        effect_time_days=effect_time_days,
        bid_guarantee_info=bid_guarantee_info,
        eval_technical=eval_technical,
        eval_financial=eval_financial,
        investor_contact=investor_contact,
        requirements_json=json.dumps(summary_obj, ensure_ascii=False),
        hsmt_crawled_at=now_iso,
        hsmt_status=hsmt_status,
    )
    return req, docs


async def fetch_all_tbmt_search_metadata(
    client: httpx.AsyncClient,
    keyword: str = "STEM",
    max_pages: int = 50,
) -> dict[str, dict[str, Any]]:
    """Fetch full smart/search raw records (including bidPrice & numBidderJoin) keyed by notifyNoStand."""
    by_key: dict[str, dict[str, Any]] = {}
    url = f"{MUASAMCONG_BASE_URL}{MUASAMCONG_SEARCH_ENDPOINT}"
    for p in range(max_pages):
        payload = build_search_payload(
            keyword=keyword,
            notice_type=NoticeType.TBMT,
            page_number=p,
            page_size=MSC_MAX_PAGE_SIZE,
        )
        resp = await client.post(url, json=payload, headers=_MSC_HEADERS)
        resp.raise_for_status()
        page = (resp.json() or {}).get("page") or {}
        content = page.get("content") or []
        if not content:
            break
        for raw in content:
            key = str(raw.get("notifyNoStand") or f"{raw.get('notifyNo','')}-{raw.get('notifyVersion','00')}")
            by_key[key] = raw
        if page.get("last") or p >= int(page.get("totalPages") or 1) - 1:
            break
    return by_key


async def fetch_hsmt_detail(
    client: httpx.AsyncClient,
    *,
    msc_id: str,
    process_apply: str = "LDT",
) -> dict[str, Any]:
    url = f"{MUASAMCONG_BASE_URL}{HSMT_DETAIL_PATH}"
    resp = await client.post(
        url,
        json={"id": msc_id, "processApply": process_apply or "LDT"},
        headers=_MSC_HEADERS,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    data = resp.json()
    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected HSMT response: {type(data).__name__}")
    return data


async def crawl_stem_details_into_db(
    db: Database,
    *,
    max_hsmt: int = 80,
    concurrency: int = 6,
) -> dict[str, int]:
    """Backfill bidPrice/metadata for all STEM tenders and crawl E-HSMT detail for top priority tenders."""
    tenders = db.list_tenders(limit=1000)
    stats = {
        "total": len(tenders),
        "meta_updated": 0,
        "hsmt_ok": 0,
        "hsmt_empty": 0,
        "hsmt_err": 0,
        "docs": 0,
    }

    async with httpx.AsyncClient(
        timeout=30.0,
        verify=_legacy_ssl_context(),
        follow_redirects=True,
    ) as client:
        # 1. Backfill smart/search metadata (bidPrice, numBidderJoin, etc.) for ALL tenders
        meta_by_key = await fetch_all_tbmt_search_metadata(client, keyword="STEM")
        for t in tenders:
            raw = meta_by_key.get(t.external_id) or meta_by_key.get(t.notify_no_stand)
            if raw:
                price_num = _safe_float(raw.get("bidPrice"))
                if price_num > 0:
                    db.update_tender_price(t.id, format_vnd(price_num))
                req, _ = parse_hsmt_detail(t, tbmt_raw=raw, hsmt_data=None)
                req.hsmt_status = "meta_only"
                db.upsert_tender_requirements(req)
                stats["meta_updated"] += 1
            else:
                req = TenderRequirements(
                    tender_id=t.id,
                    category=classify_tender(t.title, t.invest_field),
                    hsmt_status="pending",
                )
                db.upsert_tender_requirements(req)

        # 2. Prioritize ALL HH + XL/TV/HON_HOP + newest PTV tenders for full E-HSMT crawling
        hh_and_other = sorted(
            [t for t in tenders if t.invest_field != "PTV"],
            key=lambda x: x.published_at,
            reverse=True,
        )
        ptv_newest = sorted(
            [t for t in tenders if t.invest_field == "PTV"],
            key=lambda x: x.published_at,
            reverse=True,
        )
        targets = (hh_and_other + ptv_newest)[:max_hsmt]

        sem = asyncio.Semaphore(concurrency)

        async def _crawl_one(t: TenderRecord) -> None:
            raw = meta_by_key.get(t.external_id) or meta_by_key.get(t.notify_no_stand) or {}
            msc_id = str(raw.get("id") or t.msc_id or "").strip()
            proc = str(raw.get("processApply") or t.process_apply or "LDT").strip()
            if not msc_id:
                stats["hsmt_empty"] += 1
                return
            async with sem:
                try:
                    hsmt = await fetch_hsmt_detail(client, msc_id=msc_id, process_apply=proc)
                    req, docs = parse_hsmt_detail(t, tbmt_raw=raw, hsmt_data=hsmt)
                    db.upsert_tender_requirements(req)
                    if docs:
                        db.replace_tender_documents(t.id, docs)
                        stats["docs"] += len(docs)
                    if req.hsmt_status == "ok":
                        stats["hsmt_ok"] += 1
                    else:
                        stats["hsmt_empty"] += 1
                except Exception:
                    stats["hsmt_err"] += 1

        await asyncio.gather(*(_crawl_one(t) for t in targets))
    return stats


def main() -> None:
    db = Database("data/dauthau_spy.db")
    result = asyncio.run(crawl_stem_details_into_db(db, max_hsmt=90, concurrency=6))
    print("CRAWL_DETAILS_DONE:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
