"""Core domain models and invariants for dauthau-spy (Phase 2: Radar & Pipeline)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlparse


class SourceId(StrEnum):
    MUASAMCONG = "muasamcong"


SOURCE_META: dict[SourceId, dict[str, str]] = {
    SourceId.MUASAMCONG: {
        "label": "muasamcong.mof.gov.vn",
        "short": "Mua sắm công",
        "home_url": (
            "https://muasamcong.mof.gov.vn/web/guest/contractor-selection"
            "?p_p_id=egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
            "&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
            "&_egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2_render=index"
        ),
    },
}


class NoticeType(StrEnum):
    TBMT = "TBMT"
    KHLCNT = "KHLCNT"
    YCBG = "YCBG"


NOTICE_TYPE_LABELS: dict[NoticeType, str] = {
    NoticeType.TBMT: "Thông báo mời thầu (TBMT)",
    NoticeType.KHLCNT: "Kế hoạch LCNT (KHLCNT)",
    NoticeType.YCBG: "Yêu cầu báo giá (YCBG)",
}


class TenderStatus(StrEnum):
    NEW = "new"
    EVALUATING = "evaluating"
    PREPARING = "preparing"
    SUBMITTED = "submitted"
    WON = "won"
    LOST = "lost"
    IGNORED = "ignored"


STAGE_LABELS: dict[TenderStatus, str] = {
    TenderStatus.NEW: "Mới",
    TenderStatus.EVALUATING: "Thẩm định",
    TenderStatus.PREPARING: "Đang làm HSDT",
    TenderStatus.SUBMITTED: "Đã nộp",
    TenderStatus.WON: "Trúng thầu",
    TenderStatus.LOST: "Trượt",
    TenderStatus.IGNORED: "Bỏ qua",
}

ACTIVE_RADAR_STAGES: set[TenderStatus] = {
    TenderStatus.NEW,
    TenderStatus.EVALUATING,
    TenderStatus.PREPARING,
}

DEFAULT_CHECKLIST_ITEMS: list[str] = [
    "Đọc kỹ HSMT & yêu cầu kỹ thuật",
    "Khảo sát / lấy báo giá nhà cung cấp",
    "Chuẩn bị bảo lãnh dự thầu & tài chính",
    "Hoàn thiện hồ sơ năng lực & kinh nghiệm",
    "Kiểm tra & nộp HSDT trước hạn",
]


def parse_tender_status(raw: str) -> TenderStatus:
    """Map legacy 'seen' status to EVALUATING so existing Phase 1 DBs upgrade smoothly."""
    if raw == "seen":
        return TenderStatus.EVALUATING
    try:
        return TenderStatus(raw)
    except ValueError:
        return TenderStatus.NEW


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
class ChecklistItem:
    label: str
    done: bool = False


@dataclass(slots=True)
class AppSettings:
    min_price_vnd: int = 0
    max_price_vnd: int = 0
    preferred_provinces: list[str] = field(default_factory=list)
    min_days_left: int = 5
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_enabled: bool = False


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
class TenderLocation:
    prov_code: str = ""
    prov_name: str = ""
    district_name: str = ""


@dataclass(slots=True)
class TenderDocument:
    name: str
    section: str = ""
    url: str = ""
    file_id: str = ""
    bucket_name: str = ""
    file_name: str = ""
    id: int | None = None
    tender_id: int | None = None


@dataclass(slots=True)
class TenderRequirements:
    tender_id: int
    category: str = ""
    bid_price: float = 0.0
    plan_invest_total: float = 0.0
    num_bidder_join: int = 0
    num_bidder_tech: int = 0
    num_clarify_req: int = 0
    num_petition: int = 0
    min_revenue_vnd: float = 0.0
    revenue_years: int = 0
    similar_contract_value: str = ""
    similar_contract_year: int = 0
    similar_contract_desc: str = ""
    history_contract_year: int = 0
    tax_obligations_req: bool = False
    production_capacity_req: bool = False
    personnel_req: bool = False
    personnel_count: int = 0
    effect_time_days: str = ""
    bid_guarantee_info: str = ""
    eval_technical: str = ""
    eval_financial: str = ""
    investor_contact: str = ""
    requirements_json: str = ""
    hsmt_crawled_at: str = ""
    hsmt_status: str = ""


@dataclass(slots=True)
class RawTender:
    source: SourceId
    notice_type: NoticeType
    external_id: str
    title: str
    url: str
    buyer: str = ""
    price: str = ""
    location: str = ""
    field_name: str = ""
    published_at: datetime | None = None
    closing_at: datetime | None = None
    summary: str = ""
    # Extended muasamcong.mof.gov.vn fields
    msc_id: str = ""
    notify_no: str = ""
    notify_version: str = ""
    notify_no_stand: str = ""
    investor_name: str = ""
    investor_code: str = ""
    procuring_entity_name: str = ""
    plan_no: str = ""
    plan_type: str = ""
    plan_url: str = ""
    invest_field: str = ""
    bid_form: str = ""
    bid_mode: str = ""
    process_apply: str = ""
    msc_status: str = ""
    is_internet: str = ""
    prov_code: str = ""
    prov_name: str = ""
    prov_codes: list[str] = field(default_factory=list)
    locations: list[TenderLocation] = field(default_factory=list)
    bid_open_at: datetime | None = None
    crawled_at: str = ""
    raw_json: str = ""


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
    location: str = ""
    field_name: str = ""
    notes: str = ""
    checklist: list[ChecklistItem] = field(default_factory=list)
    alerted_milestones: list[str] = field(default_factory=list)
    notified_at: str | None = None
    # Extended muasamcong.mof.gov.vn fields
    msc_id: str = ""
    notify_no: str = ""
    notify_version: str = ""
    notify_no_stand: str = ""
    investor_name: str = ""
    investor_code: str = ""
    procuring_entity_name: str = ""
    plan_no: str = ""
    plan_type: str = ""
    plan_url: str = ""
    invest_field: str = ""
    bid_form: str = ""
    bid_mode: str = ""
    process_apply: str = ""
    msc_status: str = ""
    is_internet: str = ""
    prov_code: str = ""
    prov_name: str = ""
    prov_codes: list[str] = field(default_factory=list)
    bid_open_at: str = ""
    crawled_at: str = ""
    raw_json: str = ""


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
