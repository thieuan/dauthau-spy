"""Connector for muasamcong.mof.gov.vn (human-in-the-loop when reCAPTCHA is active)."""

from __future__ import annotations

import ssl

import httpx

from dauthau_spy.connectors.base import DEFAULT_HEADERS, BaseConnector, FetchOutcome
from dauthau_spy.models import KeywordRule, SourceId, SourceScanStatus

MUASAMCONG_SEARCH_PAGE = (
    "https://muasamcong.mof.gov.vn/web/guest/contractor-selection"
    "?p_p_id=egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
    "&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
    "&_egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2_render=index"
)


def _legacy_ssl_context() -> ssl.SSLContext:
    """Allow 1024-bit DH keys used by muasamcong.mof.gov.vn while keeping standard TLS."""
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT@SECLEVEL=1")
    return ctx


class MuasamcongConnector(BaseConnector):
    source_id = SourceId.MUASAMCONG

    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        urls = [
            {
                "keyword": kw,
                "url": MUASAMCONG_SEARCH_PAGE,
            }
            for kw in self.unique_keywords(rules)
        ]
        if not urls:
            urls.append({"keyword": "Mở cổng tìm kiếm", "url": MUASAMCONG_SEARCH_PAGE})
        return urls

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        quick_urls = self.build_quick_search_urls(rules)
        try:
            async with httpx.AsyncClient(
                headers=DEFAULT_HEADERS,
                timeout=self.timeout,
                verify=_legacy_ssl_context(),
                follow_redirects=True,
            ) as client:
                resp = await client.get(MUASAMCONG_SEARCH_PAGE)
                body_lower = resp.text.lower()
                if "grecaptcha" in body_lower or "recaptcha" in body_lower or resp.status_code == 403:
                    return FetchOutcome(
                        status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                        message=(
                            "muasamcong.mof.gov.vn yêu cầu xác minh Google reCAPTCHA cho API tìm kiếm. "
                            "Hãy mở trang trên trình duyệt thật (Chrome/Edge), tra cứu rồi bấm nút "
                            "trên Extension Đấu Thầu Spy (hoặc Import file CSV/Excel)."
                        ),
                        quick_search_urls=quick_urls,
                    )
                return FetchOutcome(
                    status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                    message=(
                        "muasamcong.mof.gov.vn cần thao tác người dùng trên trình duyệt (reCAPTCHA). "
                        "Dùng nút mở nhanh và tab Import Excel/CSV."
                    ),
                    quick_search_urls=quick_urls,
                )
        except Exception as exc:
            return FetchOutcome(
                status=SourceScanStatus.ERROR,
                message=f"Không thể kết nối muasamcong.mof.gov.vn: {exc}",
                quick_search_urls=quick_urls,
            )
