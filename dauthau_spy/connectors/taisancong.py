"""Live public connector for taisancong.vn via official RSS feeds."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from dauthau_spy.connectors.base import DEFAULT_HEADERS, BaseConnector, FetchOutcome
from dauthau_spy.models import (
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    SourceScanStatus,
    sanitize_http_url,
)

TAISANCONG_FEEDS: list[tuple[str, NoticeType]] = [
    (
        "https://taisancong.vn/rss_feed/niem-yet-gia-dau-gia-dau-thau/thong-tin-ban-dau-gia",
        NoticeType.DAU_GIA,
    ),
    (
        "https://taisancong.vn/rss_feed/niem-yet-gia-dau-gia-dau-thau/thong-tin-dau-thau",
        NoticeType.TBMT,
    ),
    (
        "https://taisancong.vn/rss_feed/niem-yet-gia-dau-gia-dau-thau/thong-tin-niem-yet-gia",
        NoticeType.DAU_GIA,
    ),
]

_ARTICLE_ID_RE = re.compile(r"-(\d+)\.html(?:\?.*)?$", re.IGNORECASE)
_PRICE_RE = re.compile(
    r"(?:giá\s*(?:khởi\s*điểm|gói\s*thầu|niêm\s*yết)[^\d]{0,20})([\d\.,]+\s*(?:đồng|vnđ|vnd|tỷ|triệu)?)",
    re.IGNORECASE,
)


def _extract_external_id(url: str, title: str) -> str:
    match = _ARTICLE_ID_RE.search(url)
    if match:
        return f"TSC-{match.group(1)}"
    digest = hashlib.sha1(f"{url}|{title}".encode()).hexdigest()[:12]
    return f"TSC-{digest}"


def _extract_buyer_from_title(title: str) -> str:
    if ":" in title:
        prefix = title.split(":", 1)[0].strip()
        if 4 <= len(prefix) <= 140:
            return prefix
    return ""


def _parse_pub_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def parse_rss_xml(xml_text: str, notice_type: NoticeType) -> list[RawTender]:
    """Parse taisancong.vn RSS XML into normalized RawTender items."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return []

    tenders: list[RawTender] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or item.findtext("guid") or "").strip()
        desc_raw = (item.findtext("description") or "").strip()
        pub_raw = item.findtext("pubDate")

        safe_url = sanitize_http_url(link)
        if not title or not safe_url:
            continue

        desc_text = BeautifulSoup(desc_raw, "html.parser").get_text(" ", strip=True) if desc_raw else ""
        price_match = _PRICE_RE.search(f"{title} {desc_text}")
        price = price_match.group(1).strip() if price_match else ""

        tenders.append(
            RawTender(
                source=SourceId.TAISANCONG,
                notice_type=notice_type,
                external_id=_extract_external_id(safe_url, title),
                title=title,
                url=safe_url,
                buyer=_extract_buyer_from_title(title),
                price=price,
                published_at=_parse_pub_date(pub_raw),
                closing_at=None,
                summary=desc_text[:500],
            )
        )
    return tenders


class TaisancongConnector(BaseConnector):
    source_id = SourceId.TAISANCONG

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        urls = []
        for kw in self.unique_keywords(rules):
            urls.append(
                {
                    "keyword": kw,
                    "url": f"https://taisancong.vn/tim-kiem?keyword={quote_plus(kw)}",
                }
            )
        return urls

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        quick_urls = self.build_quick_search_urls(rules)
        wanted_types = {nt for r in rules if r.enabled for nt in r.notice_types}
        selected_feeds = [
            (url, nt) for url, nt in TAISANCONG_FEEDS if not wanted_types or nt in wanted_types
        ]
        if not selected_feeds:
            selected_feeds = TAISANCONG_FEEDS

        seen_ids: set[str] = set()
        items: list[RawTender] = []
        errors: list[str] = []

        async with httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            timeout=self.timeout,
            follow_redirects=True,
        ) as client:
            for feed_url, notice_type in selected_feeds:
                try:
                    resp = await client.get(feed_url)
                    if resp.status_code == 403 or "challenge managed" in resp.text.lower():
                        return FetchOutcome(
                            status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
                            message="taisancong.vn đang yêu cầu xác minh trình duyệt.",
                            quick_search_urls=quick_urls,
                        )
                    resp.raise_for_status()
                    parsed = parse_rss_xml(resp.text, notice_type)
                    for tender in parsed:
                        if tender.external_id not in seen_ids:
                            seen_ids.add(tender.external_id)
                            items.append(tender)
                except Exception as exc:
                    errors.append(f"{feed_url.rsplit('/', 1)[-1]}: {exc}")

        if not items and errors:
            return FetchOutcome(
                status=SourceScanStatus.ERROR,
                message=f"Không thể tải dữ liệu taisancong.vn ({'; '.join(errors[:2])})",
                quick_search_urls=quick_urls,
            )

        msg = f"Đã tải {len(items)} tin công khai từ RSS taisancong.vn."
        if errors:
            msg += f" (1 số mục lỗi: {len(errors)})"
        return FetchOutcome(
            status=SourceScanStatus.OK,
            message=msg,
            items=items,
            quick_search_urls=quick_urls,
        )
