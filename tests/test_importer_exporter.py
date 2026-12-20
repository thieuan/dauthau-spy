import io

import pytest
from openpyxl import Workbook, load_workbook

from dauthau_spy.db import Database
from dauthau_spy.exporter import export_tenders_csv, export_tenders_xlsx
from dauthau_spy.importer import MAX_IMPORT_BYTES, import_tenders_file
from dauthau_spy.models import KeywordRule, NoticeType, SourceId


def test_import_csv_with_rules_and_export_neutralizes_formulas(tmp_path):
    db = Database(tmp_path / "test.db")
    db.create_rule(
        KeywordRule(
            id=None,
            name="Software",
            include_keywords=["phan mem"],
            exclude_keywords=["huy"],
            sources=[SourceId.MUASAMCONG],
            notice_types=[NoticeType.TBMT],
            days_back=0,
            enabled=True,
        )
    )

    csv_content = (
        "Mã TBMT,Tên gói thầu,Bên mời thầu,Giá gói thầu,Ngày đăng,Hạn đóng thầu,Link\n"
        "IB260001,=Phần mềm quản lý kho,Bệnh viện A,1.200.000.000,19/12/2026 - 08:30,28/12/2026,https://muasamcong.mof.gov.vn/1\n"
        "IB260002,Mua bàn ghế gỗ,Trường B,200.000.000,19/12/2026,28/12/2026,https://muasamcong.mof.gov.vn/2\n"
    ).encode("utf-8-sig")

    summary = import_tenders_file(
        db,
        filename="export.csv",
        content=csv_content,
        source=SourceId.MUASAMCONG,
        default_notice_type=NoticeType.TBMT,
        apply_rules=True,
    )
    assert summary.total_rows == 2
    assert summary.matched_rows == 1
    assert summary.new_rows == 1

    tenders = db.list_tenders()
    assert len(tenders) == 1
    assert tenders[0].external_id == "IB260001"
    assert tenders[0].published_at == "2026-12-19 08:30"

    csv_out = export_tenders_csv(tenders).decode("utf-8-sig")
    assert "'=Phần mềm quản lý kho" in csv_out

    xlsx_bytes = export_tenders_xlsx(tenders)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws is not None
    assert ws.cell(row=2, column=4).value == "'=Phần mềm quản lý kho"


def test_import_xlsx_and_reject_oversized_file(tmp_path):
    db = Database(tmp_path / "test.db")
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Mã số", "Tiêu đề", "Đơn vị", "Link"])
    ws.append(["IB260100", "Cung cấp hệ thống camera", "UBND Quận 1", "https://muasamcong.mof.gov.vn/100"])
    buf = io.BytesIO()
    wb.save(buf)

    summary = import_tenders_file(
        db,
        filename="muasamcong.xlsx",
        content=buf.getvalue(),
        source=SourceId.MUASAMCONG,
        default_notice_type=NoticeType.TBMT,
        apply_rules=False,
    )
    assert summary.new_rows == 1

    with pytest.raises(ValueError, match="10 MB"):
        import_tenders_file(
            db,
            filename="huge.csv",
            content=b"a" * (MAX_IMPORT_BYTES + 1),
            source=SourceId.MUASAMCONG,
        )
