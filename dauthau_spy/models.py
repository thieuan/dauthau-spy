"""Core domain models and invariants for dauthau-spy."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlparse


class SourceId(StrEnum):
    MUASAMCONG = "muasamcong"
    TAISANCONG = "taisancong"
    DAUTHAU_INFO = "dauthau_info"


SOURCE_META: dict[SourceId, dict[str, str]] = {
    SourceId.MUASAMCONG: {
        "label": "muasamcong.mof.gov.vn",
        "short": "Mua sắm công",
        "home_url": "https://muasamcong.mof.gov.vn/web/guest/contractor-selection",
    },
    SourceId.TAISANCONG: {
        "label": "taisancong.vn",
        "short": "Tài sản công",
        "home_url": "https://taisancong.vn/niem-yet-gia-dau-gia-dau-thau/thong-tin-ban-dau-gia",
    },
    SourceId.DAUTHAU_INFO: {
        "label": "dauthau.info",
        "short": "Dauthau.info",
        "home_url": "https://dauthau.info/",
    },
}


class NoticeType(StrEnum):
    TBMT = "TBMT"
    KHLCNT = "KHLCNT"
    DAU_GIA = "DAU_GIA"


NOTICE_TYPE_LABELS: dict[NoticeType, str] = {
    NoticeType.TBMT: "Thông báo mời thầu (TBMT)",
    NoticeType.KHLCNT: "Kế hoạch LCNT (KHLCNT)",
    NoticeType.DAU_GIA: "Đấu giá tài sản công",
}


class TenderStatus(StrEnum):
    NEW = "new"
    SEEN = "seen"


class SourceScanStatus(StrEnum):
    OK = "ok"
    BLOCKED_BOT_PROTECTION = "blocked_by_bot_protection"
    ERROR = "error"
    SKIPPED = "skipped"


def sanitize_http_url(url: str | None) -> str:
    """Allow only http/https URLs to prevent javascript:/data: XSS injection."""
    if not url:
        return ""
    trimmed = url.strip()
    parsed = urlparse(trimmed)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return trimmed
    return ""


@dataclass(slots=True)
class KeywordRule:
    id: int | None
    name: str
    include_keywords: list[str]
    exclude_keywords: list[str]
    sources: list[SourceId]
    notice_types: list[NoticeType]
    days_back: int = 7
    enabled: bool = True
    created_at: str = ""
    updated_at: str = ""


@dataclass(slots=True)
class RawTender:
    source: SourceId
    notice_type: NoticeType
    external_id: str
    title: str
    url: str
    buyer: str = ""
    price: str = ""
    published_at: datetime | None = None
    closing_at: datetime | None = None
    summary: str = ""


@dataclass(slots=True)
class TenderRecord:
    id: int
    source: SourceId
    notice_type: NoticeType
    external_id: str
    title: str
    url: str
    buyer: str
    price: str
    published_at: str
    closing_at: str
    matched_keywords: list[str]
    matched_rule_ids: list[int]
    status: TenderStatus
    first_seen_at: str
    last_seen_at: str
    notified_at: str | None = None


@dataclass(slots=True)
class SourceScanResult:
    source: SourceId
    status: SourceScanStatus
    message: str
    fetched_count: int = 0
    matched_count: int = 0
    new_count: int = 0
    duration_ms: int = 0
    quick_search_urls: list[dict[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class ScanRunSummary:
    run_id: int
    started_at: str
    finished_at: str
    total_fetched: int
    total_matched: int
    total_new: int
    sources: list[SourceScanResult] = field(default_factory=list)
