from datetime import UTC, datetime

from dauthau_spy.db import Database
from dauthau_spy.models import (
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    TenderStatus,
)


def test_rules_crud_and_toggle(tmp_path):
    db = Database(tmp_path / "test.db")
    created = db.create_rule(
        KeywordRule(
            id=None,
            name="Phần mềm",
            include_keywords=["phần mềm", "camera"],
            exclude_keywords=["thanh lý"],
            sources=[SourceId.TAISANCONG, SourceId.MUASAMCONG],
            notice_types=[NoticeType.TBMT, NoticeType.DAU_GIA],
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
        source=SourceId.TAISANCONG,
        notice_type=NoticeType.DAU_GIA,
        external_id="TSC-999",
        title="Đấu giá xe ô tô thanh lý",
        url="https://taisancong.vn/xe-o-to-999.html",
        buyer="Sở Tài chính",
        price="500.000.000 đồng",
        published_at=datetime(2026, 12, 19, 8, 0, tzinfo=UTC),
    )
    is_new_1, tid_1 = db.upsert_tender(raw, ["xe ô tô"], [1])
    assert is_new_1 is True

    db.set_tender_status(tid_1, TenderStatus.SEEN)

    # Re-upsert same (source, external_id) with another keyword -> not new, status preserved, keywords merged
    is_new_2, tid_2 = db.upsert_tender(raw, ["đấu giá"], [2])
    assert is_new_2 is False
    assert tid_2 == tid_1

    tenders = db.list_tenders()
    assert len(tenders) == 1
    assert tenders[0].status == TenderStatus.SEEN
    assert tenders[0].matched_keywords == ["xe ô tô", "đấu giá"]
    assert tenders[0].matched_rule_ids == [1, 2]
