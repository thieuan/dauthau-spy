"""Safe CSV and Excel (.xlsx) exporters with formula-injection protection."""

from __future__ import annotations

import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Font

from dauthau_spy.models import NOTICE_TYPE_LABELS, SOURCE_META, TenderRecord

EXPORT_HEADERS = [
    "Nguồn",
    "Loại tin",
    "Mã gói thầu",
    "Tiêu đề",
    "Link gốc",
    "Bên mời thầu / Chủ tài sản",
    "Giá",
    "Ngày đăng",
    "Hạn đóng thầu",
    "Từ khóa khớp",
    "Trạng thái",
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
    status_label = "Mới" if t.status.value == "new" else "Đã xem"
    return [
        _safe_cell(source_label),
        _safe_cell(type_label),
        _safe_cell(t.external_id),
        _safe_cell(t.title),
        _safe_cell(t.url),
        _safe_cell(t.buyer),
        _safe_cell(t.price),
        _safe_cell(t.published_at),
        _safe_cell(t.closing_at),
        _safe_cell(", ".join(t.matched_keywords)),
        status_label,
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
