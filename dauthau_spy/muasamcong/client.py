"""HTTP/TLS client, URL builders, and smart/search payload helpers for muasamcong.mof.gov.vn."""

from __future__ import annotations

import ssl
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from dauthau_spy.models import NoticeType

MUASAMCONG_BASE_URL = "https://muasamcong.mof.gov.vn"
MUASAMCONG_SEARCH_ENDPOINT = "/o/egp-portal-home/services/smart/search"
MUASAMCONG_PORTAL_PREFIX = "/o/egp-portal-home/services"
MUASAMCONG_PORTAL_GUEST = f"{MUASAMCONG_BASE_URL}/web/guest/contractor-selection"
MUASAMCONG_PORTLET_ID = "egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
MUASAMCONG_PORTLET_RENDER = f"_{MUASAMCONG_PORTLET_ID}_render"
MUASAMCONG_SEARCH_PAGE = (
    f"{MUASAMCONG_PORTAL_GUEST}"
    f"?p_p_id={MUASAMCONG_PORTLET_ID}"
    "&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
    f"&{MUASAMCONG_PORTLET_RENDER}=index"
)
FILE_SHARE_PREFIX = f"{MUASAMCONG_BASE_URL}/api/unau/edocproxy/file/share"
PROVINCE_API_PATH = "/o/egp-portal-personal-page/services/get/area-api"

# MSC smart/search API rejects pageSize > 10 with HTTP 400 ("PageSize unsatisfactory!!!")
MSC_MAX_PAGE_SIZE = 10

MSC_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": MUASAMCONG_PORTAL_GUEST,
}

_province_cache: list[dict[str, str]] | None = None
_province_cache_at: float = 0.0


def legacy_ssl_context() -> ssl.SSLContext:
    """Allow 1024-bit DH keys used by muasamcong.mof.gov.vn while keeping standard TLS."""
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    return ctx


def make_client(*, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        verify=legacy_ssl_context(),
        follow_redirects=True,
    )


def first_value(value: Any) -> str:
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


def build_portlet_url(render: str, query: dict[str, Any]) -> str:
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
        return build_portlet_url(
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

    default_step = (
        "request-quote-step-1" if default_type == "es-ycbg" else "notify-contractor-step-1-tbmt"
    )
    return build_portlet_url(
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
            "investField": first_value(raw.get("investField")),
            "bidForm": raw.get("bidForm") or "",
            "isInternet": "" if raw.get("isInternet") is None else str(raw.get("isInternet")),
            "caseKHKQ": raw.get("caseKHKQ") or "",
        },
    )


def build_plan_search_url(plan_no: str) -> str:
    if not plan_no:
        return ""
    return build_portlet_url("search", {"keyword": plan_no, "searchWith": "planNo,name"})


def build_search_url(keyword: str, search_with: str = "") -> str:
    query: dict[str, str] = {"keyword": keyword or ""}
    if search_with:
        query["searchWith"] = search_with
    return build_portlet_url("search", query)


def build_file_download_url(file_id: str) -> str:
    cleaned = str(file_id or "").strip()
    if not cleaned:
        return ""
    return f"{FILE_SHARE_PREFIX}/{quote(cleaned, safe='')}"


def check_json_response(resp: httpx.Response) -> Any:
    """Validate response is JSON (not 403/reCAPTCHA/HTML) before decoding."""
    text = resp.text.lstrip()
    if resp.status_code == 403 or "grecaptcha" in text.lower():
        raise PermissionError("muasamcong.mof.gov.vn yêu cầu xác minh reCAPTCHA/403.")
    if text.startswith("<!DOCTYPE") or text.startswith("<html"):
        raise PermissionError("Phản hồi HTML thay vì JSON từ muasamcong.mof.gov.vn.")
    resp.raise_for_status()
    return resp.json()


def build_search_payload(
    *,
    keyword: str = "",
    notice_type: NoticeType = NoticeType.TBMT,
    page_number: int = 0,
    page_size: int = MSC_MAX_PAGE_SIZE,
    days_back: int = 0,
    invest_fields: list[str] | None = None,
    prov_codes: list[str] | None = None,
    bid_forms: list[str] | None = None,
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
        match_fields = (
            ["notifyNo", "name", "pname", "bidName", "investorName"] if kw else ["publicDate^10"]
        )
    elif notice_type == NoticeType.KHLCNT:
        filters = [
            {"fieldName": "type", "searchType": "in", "fieldValues": ["es-plan-project-p"]},
        ]
        match_fields = (
            ["planNo", "name", "investorName", "procuringEntityName"] if kw else ["publicDate^10"]
        )
    else:
        filters = [
            {"fieldName": "type", "searchType": "in", "fieldValues": ["es-notify-contractor"]},
            {"fieldName": "caseKHKQ", "searchType": "not_in", "fieldValues": ["1"]},
        ]
        match_fields = (
            ["notifyNo", "bidName", "investorName", "procuringEntityName", "planNo"]
            if kw
            else ["publicDate^10"]
        )

    if invest_fields:
        filters.append(
            {"fieldName": "investField", "searchType": "in", "fieldValues": list(invest_fields)}
        )
    if bid_forms:
        filters.append({"fieldName": "bidForm", "searchType": "in", "fieldValues": list(bid_forms)})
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
                    "index": "es-contractor-selection",
                    "keyWord": kw,
                    "matchType": "all-1",
                    "matchFields": match_fields,
                    "filters": filters,
                }
            ],
        }
    ]


async def post_portal_service(
    client: httpx.AsyncClient,
    service_path: str,
    body: dict[str, Any],
    *,
    base_url: str = MUASAMCONG_BASE_URL,
) -> Any:
    url = f"{base_url.rstrip('/')}{MUASAMCONG_PORTAL_PREFIX}/{service_path.lstrip('/')}"
    resp = await client.post(url, json=body, headers=MSC_HEADERS)
    return check_json_response(resp)


async def fetch_provinces(
    client: httpx.AsyncClient,
    *,
    base_url: str = MUASAMCONG_BASE_URL,
    max_age_seconds: int = 86400,
) -> list[dict[str, str]]:
    """Fetch and cache Vietnamese province codes from MSC area-api."""
    global _province_cache, _province_cache_at
    if _province_cache is not None and (time.monotonic() - _province_cache_at) < max_age_seconds:
        return _province_cache

    url = f"{base_url.rstrip('/')}{PROVINCE_API_PATH}"
    resp = await client.post(
        url,
        json={"areaType": 1, "parentCode": "VN", "isValid": True},
        headers=MSC_HEADERS,
    )
    data = check_json_response(resp)
    areas = data.get("areas") if isinstance(data, dict) else []
    provinces = sorted(
        (
            {"code": str(item.get("code") or ""), "name": str(item.get("name") or "")}
            for item in (areas or [])
            if isinstance(item, dict) and item.get("status") == 1
        ),
        key=lambda x: x["name"],
    )
    _province_cache = provinces
    _province_cache_at = time.monotonic()
    return provinces
