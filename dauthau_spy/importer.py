"""Human-in-the-loop CSV and Excel (.xlsx) importer for bidding exports."""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
from dataclasses import dataclass
from datetime import UTC, datetime

from openpyxl import load_workbook

from dauthau_spy.db import Database
from dauthau_spy.matcher import match_tender_against_rules, normalize_vi
from dauthau_spy.models import NoticeType, RawTender, SourceId, sanitize_http_url

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMPORT_ROWS = 5000

_COLUMN_ALIASES: dict[str, set[str]] = {
    "external_id": {
        "ma tbmt", "ma goi thau", "ma khlcnt", "ma so", "so tbmt",
        "notifyno", "planno", "external_id", "code", "id", "ma",
    },
    "title": {
        "ten goi thau", "tieu de", "ten tai san", "ten du an", "ten ke hoach",
        "bidname", "title", "name", "noi dung", "goi thau",
    },
    "url": {
        "link", "url", "duong dan", "lien ket", "link goc", "chi tiet", "detailurl",
    },
    "buyer": {
        "ben moi thau", "chu dau tu", "don vi", "chu tai san", "co quan",
        "procuringentityname", "investorname", "buyer",
    },
    "investor_name": {"investorname", "chu dau tu"},
    "procuring_entity_name": {"procuringentityname", "ben moi thau"},
    "price": {
        "gia goi thau", "gia khoi diem", "gia", "du toan", "gia tri",
        "bidprice", "price", "tong muc dau tu",
    },
    "published_at": {
        "ngay dang", "ngay dang tai", "thoi diem dang tai", "ngay cong bo",
        "publicdate", "published_at", "ngay",
    },
    "closing_at": {
        "han dong thau", "thoi diem dong thau", "ngay dong thau", "han nop",
        "bidclosedate", "closing_at",
    },
    "bid_open_at": {"bidopendate", "thoi diem mo thau", "ngay mo thau"},
    "location": {"locations", "dia diem", "location"},
    "prov_name": {"provname", "tinh", "tinh tp", "province"},
    "invest_field": {"investfield", "linh vuc", "field_name"},
    "bid_form": {"bidform", "hinh thuc lcnt", "hinh thuc"},
    "plan_no": {"planno", "ma khlcnt"},
    "notify_version": {"notifyversion", "phien ban"},
    "msc_status": {"status", "trang thai msc"},
    "is_internet": {"isinternet", "qua mang"},
    "msc_id": {"msc_id"},
    "crawled_at": {"crawledat"},
    "notice_type": {
        "loai tin", "loai thong bao", "loai", "notice_type", "type",
    },
}


@dataclass(slots=True)
class ImportSummary:
    source: SourceId
    total_rows: int
    matched_rows: int
    new_rows: int
    skipped_rows: int
    message: str


def _map_headers(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, raw_h in enumerate(headers):
        norm = normalize_vi(str(raw_h or ""))
        if not norm:
            continue
        for canonical, aliases in _COLUMN_ALIASES.items():
            if canonical in mapping:
                continue
            if norm in aliases or any(alias in norm for alias in aliases if len(alias) >= 5):
                mapping[canonical] = idx
                break
    return mapping


def _parse_date(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    text = str(value).strip()
    if not text:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y - %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%H:%M %d/%m/%Y",
        "%d/%m/%Y",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _parse_notice_type(raw: str, default: NoticeType) -> NoticeType:
    norm = normalize_vi(raw)
    if "ycbg" in norm or "bao gia" in norm:
        return NoticeType.YCBG
    if "khlcnt" in norm or "ke hoach" in norm:
        return NoticeType.KHLCNT
    if "tbmt" in norm or "moi thau" in norm:
        return NoticeType.TBMT
    return default


def _read_csv_rows(content: bytes) -> tuple[list[str], list[list[object]]]:
    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Không đọc được bảng mã file CSV.")
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None:
        return [], []
    data_rows = [list(r) for r in itertools.islice(reader, MAX_IMPORT_ROWS)]
    return [str(c) for c in header], data_rows


def _read_xlsx_rows(content: bytes) -> tuple[list[str], list[list[object]]]:
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    try:
        ws = wb.active
        if ws is None:
            return [], []
        iterator = ws.iter_rows(values_only=True)
        header_row = next(iterator, None)
        if header_row is None:
            return [], []
        headers = [str(c or "") for c in header_row]
        data_rows: list[list[object]] = []
        for row in iterator:
            if len(data_rows) >= MAX_IMPORT_ROWS:
                break
            data_rows.append(list(row))
        return headers, data_rows
    finally:
        wb.close()


def import_tenders_file(
    db: Database,
    *,
    filename: str,
    content: bytes,
    source: SourceId,
    default_notice_type: NoticeType = NoticeType.TBMT,
    apply_rules: bool = True,
) -> ImportSummary:
    """Import CSV/Excel tender rows into SQLite with optional keyword-rule filtering."""
    if len(content) > MAX_IMPORT_BYTES:
        raise ValueError("File vượt quá giới hạn 10 MB.")

    lower_name = filename.lower()
    if lower_name.endswith(".csv"):
        headers, rows = _read_csv_rows(content)
    elif lower_name.endswith(".xlsx"):
        headers, rows = _read_xlsx_rows(content)
    else:
        raise ValueError("Chỉ hỗ trợ định dạng .csv hoặc .xlsx.")

    if not headers or not rows:
        return ImportSummary(
            source=source,
            total_rows=0,
            matched_rows=0,
            new_rows=0,
            skipped_rows=0,
            message="File không có dữ liệu để import.",
        )

    col_map = _map_headers(headers)
    if "title" not in col_map:
        raise ValueError(
            "Không tìm thấy cột tiêu đề/tên gói thầu (VD: 'Tên gói thầu', 'Tiêu đề', 'bidName', 'title')."
        )

    active_rules = db.list_rules(enabled_only=True) if apply_rules else []
    matched_rows = 0
    new_rows = 0
    skipped_rows = 0

    def _cell(row: list[object], key: str) -> object:
        idx = col_map.get(key)
        if idx is None or idx >= len(row):
            return ""
        return row[idx] if row[idx] is not None else ""

    for row in rows:
        title = str(_cell(row, "title")).strip()
        if not title:
            skipped_rows += 1
            continue

        raw_url = str(_cell(row, "url")).strip()
        safe_url = sanitize_http_url(raw_url)
        ext_id = str(_cell(row, "external_id")).strip()
        if not ext_id:
            digest = hashlib.sha1(f"{source.value}|{title}|{safe_url}".encode()).hexdigest()[:12]
            ext_id = f"IMP-{digest}"

        nt_raw = str(_cell(row, "notice_type")).strip()
        notice_type = _parse_notice_type(nt_raw, default_notice_type)

        investor_name = str(_cell(row, "investor_name")).strip()
        procuring_entity_name = str(_cell(row, "procuring_entity_name")).strip()
        buyer = str(_cell(row, "buyer")).strip() or investor_name or procuring_entity_name
        invest_field = str(_cell(row, "invest_field")).strip()
        prov_name = str(_cell(row, "prov_name")).strip()
        location = str(_cell(row, "location")).strip() or prov_name

        tender = RawTender(
            source=source,
            notice_type=notice_type,
            external_id=ext_id,
            title=title,
            url=safe_url,
            buyer=buyer,
            price=str(_cell(row, "price")).strip(),
            location=location,
            field_name=invest_field,
            published_at=_parse_date(_cell(row, "published_at")),
            closing_at=_parse_date(_cell(row, "closing_at")),
            msc_id=str(_cell(row, "msc_id")).strip(),
            notify_no=ext_id if ext_id.startswith("IB") else "",
            notify_version=str(_cell(row, "notify_version")).strip(),
            investor_name=investor_name,
            procuring_entity_name=procuring_entity_name,
            plan_no=str(_cell(row, "plan_no")).strip(),
            invest_field=invest_field,
            bid_form=str(_cell(row, "bid_form")).strip(),
            msc_status=str(_cell(row, "msc_status")).strip(),
            is_internet=str(_cell(row, "is_internet")).strip(),
            prov_name=prov_name,
            bid_open_at=_parse_date(_cell(row, "bid_open_at")),
            crawled_at=str(_cell(row, "crawled_at")).strip(),
        )

        if apply_rules and active_rules:
            matched_kws, matched_rids = match_tender_against_rules(tender, active_rules)
            if not matched_kws:
                skipped_rows += 1
                continue
        else:
            matched_kws, matched_rids = ["(Import thủ công)"], []

        is_new, _ = db.upsert_tender(tender, matched_kws, matched_rids)
        matched_rows += 1
        if is_new:
            new_rows += 1

    return ImportSummary(
        source=source,
        total_rows=len(rows),
        matched_rows=matched_rows,
        new_rows=new_rows,
        skipped_rows=skipped_rows,
        message=(
            f"Đã đọc {len(rows)} dòng: khớp {matched_rows} tin "
            f"({new_rows} tin mới, {matched_rows - new_rows} tin cập nhật/trùng)."
        ),
    )
