"""Connector for muasamcong.mof.gov.vn using the public portal smart/search API."""

from __future__ import annotations

import json
import ssl
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from dauthau_spy.connectors.base import BaseConnector, FetchOutcome
from dauthau_spy.models import (
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    SourceScanStatus,
    TenderLocation,
)

MUASAMCONG_BASE_URL = "https://muasamcong.mof.gov.vn"
MUASAMCONG_SEARCH_ENDPOINT = "/o/egp-portal-home/services/smart/search"
MUASAMCONG_PORTAL_GUEST = f"{MUASAMCONG_BASE_URL}/web/guest/contractor-selection"
MUASAMCONG_PORTLET_ID = "egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
MUASAMCONG_PORTLET_RENDER = f"_{MUASAMCONG_PORTLET_ID}_render"
MUASAMCONG_SEARCH_PAGE = (
    f"{MUASAMCONG_PORTAL_GUEST}"
    f"?p_p_id={MUASAMCONG_PORTLET_ID}"
    "&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
    f"&{MUASAMCONG_PORTLET_RENDER}=index"
)
# MSC smart/search API rejects pageSize > 10 with HTTP 400 ("PageSize unsatisfactory!!!")
MSC_MAX_PAGE_SIZE = 10

_MSC_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": MUASAMCONG_PORTAL_GUEST,
}


def _legacy_ssl_context() -> ssl.SSLContext:
    """Allow 1024-bit DH keys used by muasamcong.mof.gov.vn while keeping standard TLS."""
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    return ctx


def _first_value(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]) if value and value[0] is not None else ""
    return "" if value is None else str(value)


def parse_msc_date(value: Any) -> datetime | None:
    """Parse MSC ISO date string; naive timestamps are treated as UTC."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _tender_key(raw: dict[str, Any]) -> str:
    stand = str(raw.get("notifyNoStand") or "").strip()
    if stand:
        return stand
    notify_no = str(raw.get("notifyNo") or raw.get("planNo") or raw.get("id") or "").strip()
    notify_ver = str(raw.get("notifyVersion") or "00").strip()
    if not notify_no:
        return ""
    return f"{notify_no}-{notify_ver}"


def _build_portlet_url(render: str, query: dict[str, Any]) -> str:
    params: dict[str, str] = {
        "p_p_id": MUASAMCONG_PORTLET_ID,
        "p_p_lifecycle": "0",
        "p_p_state": "normal",
        "p_p_mode": "view",
        MUASAMCONG_PORTLET_RENDER: render,
    }
    for key, value in query.items():
        if value is not None and str(value) != "":
            params[key] = str(value)
    return f"{MUASAMCONG_PORTAL_GUEST}?{urlencode(params)}"


def build_detail_url(raw: dict[str, Any], *, default_type: str = "es-notify-contractor") -> str:
    notify_id = str(raw.get("notifyId") or raw.get("id") or "").strip()
    notify_no = str(raw.get("notifyNo") or "").strip()
    plan_no = str(raw.get("planNo") or "").strip()

    if default_type == "es-plan-project-p" and (notify_id or plan_no):
        return _build_portlet_url(
            "detail-v2",
            {
                "type": raw.get("type") or "es-plan-project-p",
                "stepCode": raw.get("stepCode") or "plan-step-1",
                "id": notify_id,
                "planNo": plan_no,
                "planType": raw.get("planType") or "",
                "planVersion": raw.get("planVersion") or "00",
            },
        )

    if not notify_id and not notify_no:
        return MUASAMCONG_PORTAL_GUEST

    default_step = "request-quote-step-1" if default_type == "es-ycbg" else "notify-contractor-step-1-tbmt"
    return _build_portlet_url(
        "detail-v2",
        {
            "type": raw.get("type") or default_type,
            "stepCode": raw.get("stepCode") or default_step,
            "id": notify_id,
            "notifyId": notify_id,
            "notifyNo": notify_no,
            "bidMode": raw.get("bidMode") or "",
            "processApply": raw.get("processApply") or "",
            "planNo": plan_no,
            "bidId": raw.get("bidId") or "",
            "investField": _first_value(raw.get("investField")),
            "bidForm": raw.get("bidForm") or "",
            "isInternet": "" if raw.get("isInternet") is None else str(raw.get("isInternet")),
            "caseKHKQ": raw.get("caseKHKQ") or "",
        },
    )


def build_plan_search_url(plan_no: str) -> str:
    if not plan_no:
        return ""
    return _build_portlet_url("search", {"keyword": plan_no, "searchWith": "planNo,name"})


def build_search_url(keyword: str, search_with: str = "") -> str:
    query: dict[str, str] = {"keyword": keyword or ""}
    if search_with:
        query["searchWith"] = search_with
    return _build_portlet_url("search", query)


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


def build_search_payload(
    *,
    keyword: str = "",
    notice_type: NoticeType = NoticeType.TBMT,
    page_number: int = 0,
    page_size: int = MSC_MAX_PAGE_SIZE,
    days_back: int = 0,
    invest_fields: list[str] | None = None,
    prov_codes: list[str] | None = None,
    sort_by: str = "publicDate",
    sort_type: str = "DESC",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Build MSC smart/search POST payload for TBMT, YCBG, or KHLCNT."""
    safe_page_size = max(1, min(int(page_size), MSC_MAX_PAGE_SIZE))
    kw = keyword.strip()

    if notice_type == NoticeType.YCBG:
        filters: list[dict[str, Any]] = [
            {"fieldName": "type", "searchType": "in", "fieldValues": ["es-ycbg"]},
        ]
        index = "es-contractor-selection"
        match_fields = (
            ["notifyNo", "name", "pname", "bidName", "investorName"] if kw else ["publicDate^10"]
        )
    elif notice_type == NoticeType.KHLCNT:
        filters = [
            {"fieldName": "type", "searchType": "in", "fieldValues": ["es-plan-project-p"]},
        ]
        index = "es-contractor-selection"
        match_fields = (
            ["planNo", "name", "investorName", "procuringEntityName"] if kw else ["publicDate^10"]
        )
    else:
        filters = [
            {"fieldName": "type", "searchType": "in", "fieldValues": ["es-notify-contractor"]},
            {"fieldName": "caseKHKQ", "searchType": "not_in", "fieldValues": ["1"]},
        ]
        index = "es-contractor-selection"
        match_fields = (
            ["notifyNo", "bidName", "investorName", "procuringEntityName", "planNo"]
            if kw
            else ["publicDate^10"]
        )

    if invest_fields:
        filters.append(
            {"fieldName": "investField", "searchType": "in", "fieldValues": list(invest_fields)}
        )
    if prov_codes:
        filters.append(
            {"fieldName": "locations.provCode", "searchType": "in", "fieldValues": list(prov_codes)}
        )
    if days_back > 0:
        ref = now or datetime.now(UTC)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=UTC)
        from_dt = (ref - timedelta(days=days_back)).astimezone(UTC)
        to_dt = ref.astimezone(UTC)
        filters.append(
            {
                "fieldName": "publicDate",
                "searchType": "range",
                "from": from_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "to": to_dt.strftime("%Y-%m-%dT%H:%M:%S.999Z"),
            }
        )

    return [
        {
            "pageSize": safe_page_size,
            "pageNumber": max(0, int(page_number)),
            "sortBy": sort_by,
            "sortType": sort_type,
            "query": [
                {
                    "index": index,
                    "keyWord": kw,
                    "matchType": "all-1",
                    "matchFields": match_fields,
                    "filters": filters,
                }
            ],
        }
    ]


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
    stand = _tender_key(raw)
    external_id = (plan_no if notice_type == NoticeType.KHLCNT and plan_no else stand) or msc_id

    if notice_type == NoticeType.YCBG:
        title = str(raw.get("name") or raw.get("pname") or _first_value(raw.get("bidName"))).strip()
    elif notice_type == NoticeType.KHLCNT:
        title = str(raw.get("name") or _first_value(raw.get("bidName")) or plan_no).strip()
    else:
        title = _first_value(raw.get("bidName")).strip() or str(raw.get("name") or "").strip()

    investor_name = str(raw.get("investorName") or "").strip()
    procuring_entity_name = str(raw.get("procuringEntityName") or "").strip()
    buyer = investor_name or procuring_entity_name
    invest_field = _first_value(raw.get("investField")).strip()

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


class MuasamcongConnector(BaseConnector):
    source_id = SourceId.MUASAMCONG

    def __init__(
        self,
        *,
        base_url: str = MUASAMCONG_BASE_URL,
        timeout: float = 30.0,
        max_pages_per_keyword: int = 3,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_pages_per_keyword = max(1, min(int(max_pages_per_keyword), 50))

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        urls = [
            {
                "keyword": kw,
                "url": build_search_url(kw, "notifyNo,bidName"),
            }
            for kw in self.unique_keywords(rules)
        ]
        if not urls:
            urls.append({"keyword": "Mở cổng tìm kiếm", "url": MUASAMCONG_SEARCH_PAGE})
        return urls

    async def search(
        self,
        client: httpx.AsyncClient,
        *,
        keyword: str = "",
        notice_type: NoticeType = NoticeType.TBMT,
        page_number: int = 0,
        days_back: int = 0,
        invest_fields: list[str] | None = None,
        prov_codes: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = build_search_payload(
            keyword=keyword,
            notice_type=notice_type,
            page_number=page_number,
            page_size=MSC_MAX_PAGE_SIZE,
            days_back=days_back,
            invest_fields=invest_fields,
            prov_codes=prov_codes,
        )
        url = f"{self.base_url}{MUASAMCONG_SEARCH_ENDPOINT}"
        resp = await client.post(url, json=payload, headers=_MSC_HEADERS)
        text = resp.text.lstrip()
        if resp.status_code == 403 or "grecaptcha" in text.lower():
            raise PermissionError("muasamcong.mof.gov.vn yêu cầu xác minh reCAPTCHA/403.")
        if text.startswith("<!DOCTYPE") or text.startswith("<html"):
            raise PermissionError("Phản hồi HTML thay vì JSON từ muasamcong.mof.gov.vn.")
        resp.raise_for_status()
        data = resp.json()
        page = data.get("page") if isinstance(data, dict) else None
        if not isinstance(page, dict) or not isinstance(page.get("content"), list):
            raise ValueError("Phản hồi API MSC thiếu page.content.")
        return page

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        quick_urls = self.build_quick_search_urls(rules)
        active_rules = [r for r in rules if r.enabled and self.source_id in r.sources]
        if not active_rules:
            return FetchOutcome(
                status=SourceScanStatus.SKIPPED,
                message="Không có bộ lọc từ khóa nào đang bật cho muasamcong.mof.gov.vn.",
                quick_search_urls=quick_urls,
            )

        # Build deduplicated (keyword, notice_type, days_back) search plan
        queries: list[tuple[str, NoticeType, int]] = []
        seen_q: set[tuple[str, NoticeType]] = set()
        for rule in active_rules:
            for kw in rule.include_keywords:
                cleaned = kw.strip()
                if not cleaned:
                    continue
                for nt in rule.notice_types:
                    key = (cleaned.lower(), nt)
                    if key not in seen_q:
                        seen_q.add(key)
                        queries.append((cleaned, nt, rule.days_back))

        crawled_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        items_by_key: dict[tuple[NoticeType, str], RawTender] = {}
        errors: list[str] = []
        blocked = False

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout,
                verify=_legacy_ssl_context(),
                follow_redirects=True,
            ) as client:
                for kw, nt, days_back in queries:
                    for page_num in range(self.max_pages_per_keyword):
                        try:
                            page = await self.search(
                                client,
                                keyword=kw,
                                notice_type=nt,
                                page_number=page_num,
                                days_back=days_back,
                            )
                        except PermissionError as exc:
                            blocked = True
                            errors.append(str(exc))
                            break
                        except Exception as exc:
                            errors.append(f"{nt.value} '{kw}': {exc}")
                            break

                        content = page.get("content") or []
                        if not content:
                            break
                        for raw in content:
                            if not isinstance(raw, dict):
                                continue
                            tender = normalize_msc_item(raw, notice_type=nt, crawled_at=crawled_at)
                            items_by_key[(nt, tender.external_id)] = tender

                        total_pages = int(page.get("totalPages") or 1)
                        if page.get("last") or page_num >= total_pages - 1:
                            break
                    if blocked:
                        break
        except Exception as exc:
            return FetchOutcome(
                status=SourceScanStatus.ERROR,
                message=f"Không thể kết nối muasamcong.mof.gov.vn: {exc}",
                quick_search_urls=quick_urls,
            )

        collected = list(items_by_key.values())
        if blocked and not collected:
            return FetchOutcome(
                status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                message=(
                    "muasamcong.mof.gov.vn chặn API tìm kiếm (reCAPTCHA/HTML). "
                    "Hãy dùng Extension Đấu Thầu Spy hoặc tab Import CSV/Excel."
                ),
                quick_search_urls=quick_urls,
            )
        if errors and not collected:
            return FetchOutcome(
                status=SourceScanStatus.ERROR,
                message=f"Lỗi quét muasamcong.mof.gov.vn: {'; '.join(errors[:3])}",
                quick_search_urls=quick_urls,
            )

        note = f" (có {len(errors)} cảnh báo nhỏ)" if errors else ""
        return FetchOutcome(
            status=SourceScanStatus.OK,
            message=f"Đã tải {len(collected)} bản ghi từ muasamcong.mof.gov.vn API{note}.",
            items=collected,
            quick_search_urls=quick_urls,
        )
