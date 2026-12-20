"""Connector for dauthau.info (human-in-the-loop when Cloudflare challenge is active)."""

from __future__ import annotations

from urllib.parse import quote_plus

import httpx

from dauthau_spy.connectors.base import DEFAULT_HEADERS, BaseConnector, FetchOutcome
from dauthau_spy.models import KeywordRule, SourceId, SourceScanStatus


class DauthauInfoConnector(BaseConnector):
    source_id = SourceId.DAUTHAU_INFO

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        urls = [
            {
                "keyword": kw,
                "url": f"https://dauthau.info/dau-thau/tim-kiem/?q={quote_plus(kw)}",
            }
            for kw in self.unique_keywords(rules)
        ]
        if not urls:
            urls.append({"keyword": "Mở dauthau.info", "url": "https://dauthau.info/"})
        return urls

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        quick_urls = self.build_quick_search_urls(rules)
        try:
            async with httpx.AsyncClient(
                headers=DEFAULT_HEADERS,
                timeout=self.timeout,
                follow_redirects=True,
            ) as client:
                resp = await client.get("https://dauthau.info/")
                body_lower = resp.text.lower()
                is_cf = (
                    resp.status_code in {403, 503}
                    or "challenge managed" in body_lower
                    or "just a moment" in body_lower
                    or "cf-mitigated" in {k.lower() for k in resp.headers}
                )
                if is_cf:
                    return FetchOutcome(
                        status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                        message=(
                            "dauthau.info đang bật Cloudflare Challenge Managed nên không thể "
                            "quét tự động bằng HTTP. Hãy bấm 'Mở trình duyệt' theo từng từ khóa "
                            "hoặc xuất file CSV/Excel từ tài khoản của bạn rồi Import."
                        ),
                        quick_search_urls=quick_urls,
                    )
                return FetchOutcome(
                    status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                    message=(
                        "dauthau.info cần xem trực tiếp trên trình duyệt hoặc nhập qua tab Import CSV/Excel."
                    ),
                    quick_search_urls=quick_urls,
                )
        except Exception as exc:
            return FetchOutcome(
                status=SourceScanStatus.ERROR,
                message=f"Không thể kết nối dauthau.info: {exc}",
                quick_search_urls=quick_urls,
            )
