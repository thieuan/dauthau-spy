import sqlite3
from datetime import UTC, datetime

from dauthau_spy.db import Database
from dauthau_spy.models import (
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    TenderDocument,
    TenderLocation,
    TenderStatus,
)


def test_rules_crud_and_toggle(tmp_path):
    db = Database(tmp_path / "test.db")
    created = db.create_rule(
        KeywordRule(
            id=None,
            name="Phần mềm",
            include_keywords=["phần mềm", "camera"],
            exclude_keywords=["bảo trì"],
            sources=[SourceId.MUASAMCONG],
            notice_types=[NoticeType.TBMT, NoticeType.KHLCNT],
            days_back=14,
            enabled=True,
        )
    )
    assert created.id is not None
    assert created.enabled is True

    toggled = db.toggle_rule(created.id)
    assert toggled is not None and toggled.enabled is False
    assert db.list_rules(enabled_only=True) == []

    assert db.delete_rule(created.id) is True
    assert db.get_rule(created.id) is None


def test_tender_deduplication_and_status(tmp_path):
    db = Database(tmp_path / "test.db")
    raw = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB26000999-00",
        title="Mua sắm hệ thống camera và phần mềm quản lý",
        url="https://muasamcong.mof.gov.vn/detail/999",
        buyer="Sở Tài chính",
        price="500.000.000 đồng",
        published_at=datetime(2026, 12, 19, 8, 0, tzinfo=UTC),
    )
    is_new_1, tid_1 = db.upsert_tender(raw, ["camera"], [1])
    assert is_new_1 is True

    db.set_tender_status(tid_1, TenderStatus.PREPARING)

    is_new_2, tid_2 = db.upsert_tender(raw, ["phần mềm"], [2])
    assert is_new_2 is False
    assert tid_2 == tid_1

    tenders = db.list_tenders()
    assert len(tenders) == 1
    assert tenders[0].status == TenderStatus.PREPARING
    assert tenders[0].matched_keywords == ["camera", "phần mềm"]
    assert tenders[0].matched_rule_ids == [1, 2]
    assert len(tenders[0].checklist) == 5


def test_msc_extended_fields_locations_documents_and_filters(tmp_path):
    db = Database(tmp_path / "msc.db")
    raw = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB2600638490-00",
        title="Gói thầu số 06: Mua sắm, cung cấp lắp đặt thiết bị phòng STEM",
        url="https://muasamcong.mof.gov.vn/web/guest/contractor-selection?id=1",
        buyer="Ban Quản lý dự án đầu tư - hạ tầng xã Chuyên Mỹ",
        location="Thành phố Hà Nội - Huyện Phú Xuyên",
        field_name="HH",
        published_at=datetime(2026, 12, 17, 17, 20, tzinfo=UTC),
        closing_at=datetime(2026, 12, 26, 10, 0, tzinfo=UTC),
        bid_open_at=datetime(2026, 12, 26, 10, 30, tzinfo=UTC),
        msc_id="abc-123",
        notify_no="IB2600638490",
        notify_version="00",
        notify_no_stand="IB2600638490-00",
        investor_name="Ban Quản lý dự án đầu tư - hạ tầng xã Chuyên Mỹ",
        investor_code="vnz001",
        plan_no="PL2600123456",
        invest_field="HH",
        bid_form="DTRR",
        bid_mode="1_MTHS",
        process_apply="LDT",
        msc_status="PUBLISHED",
        is_internet="1",
        prov_code="01",
        prov_name="Thành phố Hà Nội",
        prov_codes=["01", "33"],
        locations=[
            TenderLocation(prov_code="01", prov_name="Thành phố Hà Nội", district_name="Huyện Phú Xuyên"),
            TenderLocation(prov_code="33", prov_name="Tỉnh Hưng Yên", district_name=""),
        ],
        raw_json='{"notifyNo":"IB2600638490"}',
    )
    is_new, tid = db.upsert_tender(raw, ["STEM"], [1])
    assert is_new is True

    docs = [
        TenderDocument(
            name="E-HSMT.pdf",
            section="Chương V",
            url="https://muasamcong.mof.gov.vn/api/unau/edocproxy/file/share/file1",
            file_id="file1",
        )
    ]
    db.replace_tender_documents(tid, docs)

    loaded = db.get_tender(tid)
    assert loaded is not None
    assert loaded.notify_no == "IB2600638490"
    assert loaded.invest_field == "HH"
    assert loaded.plan_no == "PL2600123456"
    assert loaded.prov_codes == ["01", "33"]
    assert loaded.bid_open_at == "2026-12-26 10:30"

    assert len(db.list_tender_locations(tid)) == 2
    assert db.list_tender_documents(tid)[0].file_id == "file1"

    assert len(db.list_tenders(invest_field="HH")) == 1
    assert len(db.list_tenders(invest_field="PTV")) == 0
    assert len(db.list_tenders(prov_code="33")) == 1
    assert len(db.list_tenders(q="PL2600123456")) == 1


def test_legacy_db_migration_adds_msc_columns(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tenders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            notice_type TEXT NOT NULL,
            external_id TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            buyer TEXT NOT NULL DEFAULT '',
            price TEXT NOT NULL DEFAULT '',
            published_at TEXT NOT NULL DEFAULT '',
            closing_at TEXT NOT NULL DEFAULT '',
            matched_keywords TEXT NOT NULL DEFAULT '[]',
            matched_rule_ids TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'new',
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            notified_at TEXT,
            UNIQUE(source, external_id)
        );
        INSERT INTO tenders (
            source, notice_type, external_id, title, url, first_seen_at, last_seen_at
        ) VALUES (
            'muasamcong', 'TBMT', 'OLD-01', 'Gói cũ', 'https://muasamcong.mof.gov.vn',
            '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_path)
    tenders = db.list_tenders()
    assert len(tenders) == 1
    assert tenders[0].external_id == "OLD-01"
    assert tenders[0].invest_field == ""
    assert tenders[0].prov_codes == []
