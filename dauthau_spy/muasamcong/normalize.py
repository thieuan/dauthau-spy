"""Normalization, classification, and formatting helpers for MSC procurement records."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from dauthau_spy.matcher import normalize_vi
from dauthau_spy.models import NoticeType, RawTender, SourceId, TenderLocation
from dauthau_spy.muasamcong.client import (
    build_detail_url,
    build_plan_search_url,
    first_value,
    parse_msc_date,
)

CATEGORY_LABELS: dict[str, str] = {
    "equipment": "Thiết bị & Phòng STEM",
    "teaching": "Tổ chức giảng dạy / Dịch vụ STEM",
    "construction": "Xây dựng & Hạ tầng STEM",
    "consulting": "Tư vấn / Thẩm định",
    "other": "Khác",
}


def tender_key(raw: dict[str, Any]) -> str:
    """Return canonical dedup key (`notifyNoStand` or `<notifyNo>-<version>`)."""
    stand = str(raw.get("notifyNoStand") or "").strip()
    if stand:
        return stand
    notify_no = str(raw.get("notifyNo") or raw.get("planNo") or raw.get("id") or "").strip()
    notify_ver = str(raw.get("notifyVersion") or "00").strip() or "00"
    if not notify_no:
        return ""
    return f"{notify_no}-{notify_ver}"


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


def extract_locations(raw_locations: Any) -> tuple[list[TenderLocation], str, str, str, list[str]]:
    if not isinstance(raw_locations, list) or not raw_locations:
        return [], "", "", "", []
    items: list[TenderLocation] = []
    joined_parts: list[str] = []
    prov_codes: list[str] = []
    prov_names: list[str] = []
    for loc in raw_locations:
        if not isinstance(loc, dict):
            continue
        p_code = str(loc.get("provCode") or "").strip()
        p_name = str(loc.get("provName") or "").strip()
        d_name = str(loc.get("districtName") or "").strip()
        items.append(TenderLocation(prov_code=p_code, prov_name=p_name, district_name=d_name))
        seg = " - ".join(s for s in (p_name, d_name) if s)
        if seg:
            joined_parts.append(seg)
        if p_code and p_code not in prov_codes:
            prov_codes.append(p_code)
        if p_name and p_name not in prov_names:
            prov_names.append(p_name)
    return (
        items,
        "; ".join(joined_parts),
        prov_codes[0] if prov_codes else "",
        "; ".join(prov_names),
        prov_codes,
    )


def normalize_msc_item(
    raw: dict[str, Any],
    *,
    notice_type: NoticeType = NoticeType.TBMT,
    crawled_at: str = "",
) -> RawTender:
    """Map a single raw MSC smart/search record into a dauthau-spy RawTender."""
    now_iso = crawled_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    default_type = (
        "es-ycbg"
        if notice_type == NoticeType.YCBG
        else ("es-plan-project-p" if notice_type == NoticeType.KHLCNT else "es-notify-contractor")
    )
    notify_no = str(raw.get("notifyNo") or "").strip()
    notify_version = str(raw.get("notifyVersion") or "").strip()
    plan_no = str(raw.get("planNo") or "").strip()
    msc_id = str(raw.get("id") or raw.get("notifyId") or "").strip()
    stand = tender_key(raw)
    external_id = (plan_no if notice_type == NoticeType.KHLCNT and plan_no else stand) or msc_id

    if notice_type == NoticeType.YCBG:
        title = str(raw.get("name") or raw.get("pname") or first_value(raw.get("bidName"))).strip()
    elif notice_type == NoticeType.KHLCNT:
        title = str(raw.get("name") or first_value(raw.get("bidName")) or plan_no).strip()
    else:
        title = first_value(raw.get("bidName")).strip() or str(raw.get("name") or "").strip()

    investor_name = str(raw.get("investorName") or "").strip()
    procuring_entity_name = str(raw.get("procuringEntityName") or "").strip()
    buyer = investor_name or procuring_entity_name
    invest_field = first_value(raw.get("investField")).strip()

    locations, location_str, prov_code, prov_name, prov_codes = extract_locations(raw.get("locations"))
    detail_url = build_detail_url(raw, default_type=default_type)
    plan_url = build_plan_search_url(plan_no) if plan_no else ""
    price_val = raw.get("bidPrice") or raw.get("estimatePrice") or ""
    price = str(price_val).strip() if price_val not in (None, "") else ""
    is_internet_raw = raw.get("isInternet")
    is_internet = "" if is_internet_raw is None else str(is_internet_raw)

    return RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=notice_type,
        external_id=external_id,
        title=title or external_id,
        url=detail_url,
        buyer=buyer,
        price=price,
        location=location_str,
        field_name=invest_field,
        published_at=parse_msc_date(raw.get("publicDate") or raw.get("originalPublicDate")),
        closing_at=parse_msc_date(raw.get("bidCloseDate")),
        summary=f"{plan_no} {procuring_entity_name}".strip(),
        msc_id=msc_id,
        notify_no=notify_no,
        notify_version=notify_version,
        notify_no_stand=stand,
        investor_name=investor_name,
        investor_code=str(raw.get("investorCode") or "").strip(),
        procuring_entity_name=procuring_entity_name,
        plan_no=plan_no,
        plan_type=str(raw.get("planType") or "").strip(),
        plan_url=plan_url,
        invest_field=invest_field,
        bid_form=str(raw.get("bidForm") or "").strip(),
        bid_mode=str(raw.get("bidMode") or "").strip(),
        process_apply=str(raw.get("processApply") or "").strip(),
        msc_status=str(raw.get("status") or "").strip(),
        is_internet=is_internet,
        prov_code=prov_code,
        prov_name=prov_name,
        prov_codes=prov_codes,
        locations=locations,
        bid_open_at=parse_msc_date(raw.get("bidOpenDate")),
        crawled_at=now_iso,
        raw_json=json.dumps(raw, ensure_ascii=False),
    )
