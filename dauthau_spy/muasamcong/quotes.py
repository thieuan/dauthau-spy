"""Request-for-quote (YCBG / es-ycbg) helpers ported from muasamcong-main/src/quotes.js."""

from __future__ import annotations

from typing import Any

import httpx

from dauthau_spy.models import NoticeType, RawTender
from dauthau_spy.muasamcong.client import (
    MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_SEARCH_ENDPOINT,
    build_search_payload,
    check_json_response,
)
from dauthau_spy.muasamcong.hsmt import download_msc_file
from dauthau_spy.muasamcong.normalize import normalize_msc_item

REQUEST_QUOTE_DETAIL_PATH = "/o/egp-portal-contractor-selection-v2/services/get-request-quote"

QUOTE_BID_FORMS: list[dict[str, str]] = [
    {"value": "HHDVK", "label": "Gói thầu hàng hóa/dịch vụ"},
    {"value": "VATTU", "label": "Vật tư"},
    {"value": "VATTU_ALL", "label": "Vật tư (tất cả)"},
    {"value": "THUOC", "label": "Thuốc"},
    {"value": "HH", "label": "Hàng hóa"},
]


async def search_quotes(
    client: httpx.AsyncClient,
    *,
    keyword: str = "",
    bid_forms: list[str] | None = None,
    prov_codes: list[str] | None = None,
    days_back: int = 0,
    page_number: int = 0,
    page_size: int = MSC_MAX_PAGE_SIZE,
    base_url: str = MUASAMCONG_BASE_URL,
) -> tuple[list[RawTender], dict[str, Any]]:
    payload = build_search_payload(
        keyword=keyword,
        notice_type=NoticeType.YCBG,
        page_number=page_number,
        page_size=page_size,
        days_back=days_back,
        bid_forms=bid_forms,
        prov_codes=prov_codes,
    )
    url = f"{base_url.rstrip('/')}{MUASAMCONG_SEARCH_ENDPOINT}"
    resp = await client.post(url, json=payload, headers=MSC_HEADERS)
    data = check_json_response(resp)
    page = data.get("page") if isinstance(data, dict) else {}
    content = page.get("content") or []
    items = [
        normalize_msc_item(raw, notice_type=NoticeType.YCBG)
        for raw in content
        if isinstance(raw, dict)
    ]
    return items, page


async def fetch_quote_detail(
    client: httpx.AsyncClient,
    quote_id: str,
    *,
    base_url: str = MUASAMCONG_BASE_URL,
) -> dict[str, Any] | None:
    url = f"{base_url.rstrip('/')}{REQUEST_QUOTE_DETAIL_PATH}"
    resp = await client.post(url, json={"id": quote_id}, headers=MSC_HEADERS)
    data = check_json_response(resp)
    if not isinstance(data, dict):
        return None
    detail = data.get("bidoRequestQuote")
    return detail if isinstance(detail, dict) else None


async def fetch_quote_decision_file(
    client: httpx.AsyncClient,
    quote_id: str,
    *,
    base_url: str = MUASAMCONG_BASE_URL,
) -> tuple[str, bytes] | None:
    """Return (file_name, bytes) for a quote approval decision PDF if available."""
    detail = await fetch_quote_detail(client, quote_id, base_url=base_url)
    if not detail:
        return None
    file_info = detail.get("requestQuoteFile") or {}
    file_id = str(file_info.get("decisionFileId") or "").strip()
    if not file_id:
        return None
    file_name = str(file_info.get("decisionFileName") or "quyet-dinh-phe-duyet.pdf").strip()
    content = await download_msc_file(client, file_id)
    return file_name, content
