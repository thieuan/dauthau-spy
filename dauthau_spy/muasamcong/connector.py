"""BaseConnector implementation backed by the dauthau_spy.muasamcong package."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from dauthau_spy.connectors.base import BaseConnector, FetchOutcome
from dauthau_spy.models import KeywordRule, NoticeType, RawTender, SourceId, SourceScanStatus
from dauthau_spy.muasamcong.client import (
    MSC_HEADERS,
    MSC_MAX_PAGE_SIZE,
    MUASAMCONG_BASE_URL,
    MUASAMCONG_SEARCH_ENDPOINT,
    MUASAMCONG_SEARCH_PAGE,
    build_search_payload,
    build_search_url,
    check_json_response,
    make_client,
)
from dauthau_spy.muasamcong.normalize import normalize_msc_item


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
        resp = await client.post(url, json=payload, headers=MSC_HEADERS)
        data = check_json_response(resp)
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
            async with make_client(timeout=self.timeout) as client:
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
