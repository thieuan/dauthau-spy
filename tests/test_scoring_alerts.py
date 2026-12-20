from datetime import UTC, datetime, timedelta

from dauthau_spy.alerts import check_and_send_deadline_alerts
from dauthau_spy.db import Database
from dauthau_spy.models import (
    AppSettings,
    NoticeType,
    RawTender,
    SourceId,
    TenderRecord,
    TenderStatus,
)
from dauthau_spy.scoring import compute_deadline_info, parse_vnd_amount, score_tender


def test_parse_vnd_amount_formats():
    assert parse_vnd_amount("1.500.000.000 VNĐ") == 1_500_000_000
    assert parse_vnd_amount("2,5 tỷ đồng") == 2_500_000_000
    assert parse_vnd_amount("850 triệu") == 850_000_000
    assert parse_vnd_amount("") is None


def test_compute_deadline_info_tiers():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    assert compute_deadline_info("2026-12-20 20:00", now=now).urgency == "critical"
    assert compute_deadline_info("2026-12-22 12:00", now=now).urgency == "warning"
    assert compute_deadline_info("2026-12-30 12:00", now=now).urgency == "normal"
    assert compute_deadline_info("2026-12-19 12:00", now=now).urgency == "expired"
    assert compute_deadline_info("", now=now).urgency == "unknown"


def test_score_tender_full_100_points():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    settings = AppSettings(
        min_price_vnd=500_000_000,
        max_price_vnd=10_000_000_000,
        preferred_provinces=["Hà Nội", "Hải Phòng"],
        min_days_left=5,
    )
    tender = TenderRecord(
        id=1,
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB260001-00",
        title="Lắp đặt hệ thống PCCC và báo cháy",
        url="https://muasamcong.mof.gov.vn/1",
        buyer="Ban QLDA Hà Nội",
        price="2.500.000.000 VNĐ",
        location="Thành phố Hà Nội",
        published_at="2026-12-18 09:00",
        closing_at="2026-12-30 09:00",
        matched_keywords=["PCCC", "báo cháy"],
        matched_rule_ids=[1],
        status=TenderStatus.NEW,
        first_seen_at="2026-12-20T08:00:00Z",
        last_seen_at="2026-12-20T08:00:00Z",
    )
    ms = score_tender(tender, settings, now=now)
    assert ms.total == 100
    assert ms.tier == "high"
    assert len(ms.reasons) == 4


async def test_deadline_alerts_deduplicate_milestones(tmp_path, monkeypatch):
    db = Database(tmp_path / "alerts.db")
    db.save_settings(
        AppSettings(
            telegram_bot_token="123:fake",
            telegram_chat_id="-100123",
            telegram_enabled=True,
        )
    )
    soon = datetime.now(UTC) + timedelta(hours=12)
    db.upsert_tender(
        RawTender(
            source=SourceId.MUASAMCONG,
            notice_type=NoticeType.TBMT,
            external_id="IB-URGENT",
            title="Gói thầu PCCC gấp",
            url="https://muasamcong.mof.gov.vn/urgent",
            closing_at=soon,
        ),
        ["PCCC"],
        [1],
    )

    sent_messages: list[str] = []

    async def _fake_send(token: str, chat_id: str, text: str, **kwargs):
        sent_messages.append(text)
        return True, "ok"

    monkeypatch.setattr("dauthau_spy.alerts.send_telegram_message", _fake_send)

    sent1, _ = await check_and_send_deadline_alerts(db)
    assert sent1 == 1
    assert len(sent_messages) == 1
    assert "GẤP" in sent_messages[0]

    # Second run must NOT resend the same 24h milestone
    sent2, _ = await check_and_send_deadline_alerts(db)
    assert sent2 == 0
    assert len(sent_messages) == 1
