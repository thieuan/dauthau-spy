"""Safe CSV and Excel (.xlsx) exporters with formula-injection protection."""

from __future__ import annotations

import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Font

from dauthau_spy.models import NOTICE_TYPE_LABELS, SOURCE_META, STAGE_LABELS, TenderRecord

EXPORT_HEADERS = [
    "Nguồn",
    "Loại tin",
    "Mã gói thầu",
    "Tiêu đề",
    "Link gốc",
    "Bên mời thầu / Chủ đầu tư",
    "Lĩnh vực",
    "Hình thức LCNT",
    "Mã KHLCNT",
    "Tỉnh/TP",
    "Địa điểm",
    "Giá",
    "Ngày đăng",
    "Thời điểm mở thầu",
    "Hạn đóng thầu",
    "Từ khóa khớp",
    "Giai đoạn",
    "Ghi chú",
    "Phát hiện lúc",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value: str) -> str:
    if value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _tender_to_row(t: TenderRecord) -> list[str]:
    source_label = SOURCE_META.get(t.source, {}).get("label", t.source.value)
    type_label = NOTICE_TYPE_LABELS.get(t.notice_type, t.notice_type.value)
    stage_label = STAGE_LABELS.get(t.status, t.status.value)
    return [
        _safe_cell(source_label),
        _safe_cell(type_label),
        _safe_cell(t.external_id),
        _safe_cell(t.title),
        _safe_cell(t.url),
        _safe_cell(t.buyer),
        _safe_cell(t.invest_field or t.field_name),
        _safe_cell(t.bid_form),
        _safe_cell(t.plan_no),
        _safe_cell(t.prov_name),
        _safe_cell(t.location),
        _safe_cell(t.price),
        _safe_cell(t.published_at),
        _safe_cell(t.bid_open_at),
        _safe_cell(t.closing_at),
        _safe_cell(", ".join(t.matched_keywords)),
        stage_label,
        _safe_cell(t.notes),
        t.first_seen_at,
    ]


def export_tenders_csv(tenders: list[TenderRecord]) -> bytes:
    """Return UTF-8 BOM CSV bytes so Excel on Windows displays Vietnamese properly."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_HEADERS)
    for t in tenders:
        writer.writerow(_tender_to_row(t))
    return buf.getvalue().encode("utf-8-sig")


def export_tenders_xlsx(tenders: list[TenderRecord]) -> bytes:
    """Return .xlsx workbook bytes."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "KetQuaDauThau"

    ws.append(EXPORT_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for t in tenders:
        ws.append(_tender_to_row(t))

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
