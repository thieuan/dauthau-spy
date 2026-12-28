"""E-HSMT detail crawler, webform parser, and file downloader for muasamcong.mof.gov.vn."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from dauthau_spy.db import Database
from dauthau_spy.models import NoticeType, TenderDocument, TenderRecord, TenderRequirements
from dauthau_spy.muasamcong.client import (
    MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_SEARCH_ENDPOINT,
    build_file_download_url,
    build_search_payload,
    check_json_response,
    make_client,
)
from dauthau_spy.muasamcong.normalize import classify_tender, format_vnd, tender_key

logger = logging.getLogger(__name__)

HSMT_DETAIL_PATH = "/o/egp-portal-contractor-selection-v2/services/lcnt_tbmt_hsmt?token=x"

EVAL_TECH_LABELS: dict[str, str] = {
    "0": "Đạt / Không đạt",
    "1": "Chấm điểm",
}

EVAL_FIN_LABELS: dict[str, str] = {
    "0": "Giá thấp nhất",
    "1": "Giá đánh giá",
    "2": "Kết hợp kỹ thuật & giá",
}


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


def _append_doc(
    out: list[TenderDocument],
    seen_ids: set[str],
    *,
    file_id: str,
    file_name: str,
    section: str,
) -> None:
    fid = str(file_id or "").strip()
    fname = str(file_name or "").strip()
    if not fid or not fname or fid in seen_ids:
        return
    seen_ids.add(fid)
    out.append(
        TenderDocument(
            name=fname,
            section=section,
            url=build_file_download_url(fid),
            file_id=fid,
            file_name=fname,
        )
    )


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
    _append_doc(
        out,
        seen_ids,
        file_id=str(node.get("fileId") or node.get("publicFileId") or ""),
        file_name=str(node.get("fileName") or ""),
        section=section,
    )


def parse_hsmt_detail(
    tender: TenderRecord,
    *,
    tbmt_raw: dict[str, Any] | None = None,
    hsmt_data: dict[str, Any] | None = None,
    plan_raw: dict[str, Any] | None = None,
    crawled_at: str = "",
) -> tuple[TenderRequirements, list[TenderDocument]]:
    """Parse structured E-HSMT JSON webforms into TenderRequirements and TenderDocuments."""
    now_iso = crawled_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = tbmt_raw or {}
    hsmt = hsmt_data or {}
    plan = plan_raw or {}

    bid_price = _safe_float(raw.get("bidPrice"))
    plan_invest_total = _safe_float(plan.get("investTotal"))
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

        for file_key, label in (
            ("fileTech", "Chương V - Yêu cầu kỹ thuật"),
            ("fileName1", "Tiêu chuẩn đánh giá kỹ thuật"),
            ("fileName2", "Tiêu chuẩn đánh giá kỹ thuật"),
            ("fileName", "Tài liệu đánh giá"),
        ):
            _extract_file_refs(fv.get(file_key), section=label, seen_ids=seen_file_ids, out=docs)

        _append_doc(
            docs,
            seen_file_ids,
            file_id=str(fv.get("attachFileId") or ""),
            file_name=str(fv.get("attachFileName") or ""),
            section=f"Đính kèm ({fc})",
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
            _append_doc(
                docs,
                seen_file_ids,
                file_id=str(fv.get("contractFileId") or ""),
                file_name=str(fv.get("contractFileName") or ""),
                section="Dự thảo hợp đồng",
            )

    offline = hsmt.get("bidInvContractorOfflineDTO") or {}
    if isinstance(offline, dict):
        for id_k, name_k, section in (
            ("decisionFileId", "decisionFileName", "QĐ phê duyệt HSMT"),
            ("fileId", "fileName", "HSMT đầy đủ"),
            ("briefFileId", "briefFileName", "Tóm tắt HSMT"),
            ("otherFileId", "otherFileName", "Tài liệu khác"),
        ):
            _append_doc(
                docs,
                seen_file_ids,
                file_id=str(offline.get(id_k) or ""),
                file_name=str(offline.get(name_k) or ""),
                section=section,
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
        plan_invest_total=plan_invest_total,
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
    base_url: str = MUASAMCONG_BASE_URL,
) -> dict[str, dict[str, Any]]:
    """Fetch full smart/search raw records (bidPrice, numBidderJoin, etc.) keyed by tender_key."""
    by_key: dict[str, dict[str, Any]] = {}
    url = f"{base_url.rstrip('/')}{MUASAMCONG_SEARCH_ENDPOINT}"
    for page_num in range(max_pages):
        payload = build_search_payload(
            keyword=keyword,
            notice_type=NoticeType.TBMT,
            page_number=page_num,
            page_size=MSC_MAX_PAGE_SIZE,
        )
        resp = await client.post(url, json=payload, headers=MSC_HEADERS)
        data = check_json_response(resp)
        page = data.get("page") if isinstance(data, dict) else {}
        content = page.get("content") or []
        if not content:
            break
        for raw in content:
            if not isinstance(raw, dict):
                continue
            key = tender_key(raw)
            if key:
                by_key[key] = raw
        if page.get("last") or page_num >= int(page.get("totalPages") or 1) - 1:
            break
    return by_key


async def fetch_hsmt_detail(
    client: httpx.AsyncClient,
    *,
    msc_id: str,
    process_apply: str = "LDT",
    base_url: str = MUASAMCONG_BASE_URL,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}{HSMT_DETAIL_PATH}"
    resp = await client.post(
        url,
        json={"id": msc_id, "processApply": process_apply or "LDT"},
        headers=MSC_HEADERS,
    )
    data = check_json_response(resp)
    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected HSMT response: {type(data).__name__}")
    return data


async def download_msc_file(
    client: httpx.AsyncClient,
    file_id: str,
    *,
    timeout: float = 60.0,
) -> bytes:
    """Download a public attachment PDF/DOCX from MSC edocproxy share endpoint."""
    url = build_file_download_url(file_id)
    if not url:
        raise ValueError("Thiếu file_id để tải tệp từ MSC.")
    headers = {
        "Accept": "*/*",
        "User-Agent": MSC_HEADERS["User-Agent"],
        "Referer": MSC_HEADERS["Referer"],
    }
    resp = await client.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.content
    head = data[:80].decode("utf-8", errors="ignore").lower()
    if len(data) < 64 or "<html" in head or "<!doctype" in head:
        raise PermissionError("Cổng MSC trả HTML thay vì tệp nhị phân.")
    return data


async def crawl_stem_details_into_db(
    db: Database,
    *,
    keyword: str = "STEM",
    max_hsmt: int = 90,
    concurrency: int = 6,
) -> dict[str, int]:
    """Backfill bidPrice/metadata and crawl E-HSMT details for prioritized tenders."""
    tenders = db.list_tenders(limit=5000)
    stats = {
        "total": len(tenders),
        "meta_updated": 0,
        "hsmt_ok": 0,
        "hsmt_empty": 0,
        "hsmt_err": 0,
        "docs": 0,
    }

    async with make_client(timeout=30.0) as client:
        meta_by_key = await fetch_all_tbmt_search_metadata(client, keyword=keyword)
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
                db.upsert_tender_requirements(
                    TenderRequirements(
                        tender_id=t.id,
                        category=classify_tender(t.title, t.invest_field),
                        hsmt_status="pending",
                    )
                )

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
                except Exception as exc:
                    logger.warning("Failed to crawl HSMT for %s: %s", t.external_id, exc)
                    stats["hsmt_err"] += 1

        await asyncio.gather(*(_crawl_one(t) for t in targets))
    return stats
