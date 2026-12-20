from datetime import UTC, datetime, timedelta

from dauthau_spy.matcher import (
    match_rule,
    match_tender_against_rules,
    normalize_vi,
    parse_keyword_list,
)
from dauthau_spy.models import KeywordRule, NoticeType, RawTender, SourceId


def test_normalize_vi_handles_accents_punctuation_and_d_stroke():
    assert normalize_vi("Đấu thầu Đất đai & Phần mềm") == "dau thau dat dai phan mem"
    assert normalize_vi("Hệ thống phòng cháy, chữa cháy - PCCC") == "he thong phong chay chua chay pccc"
    assert normalize_vi("  PHẦN   MỀM  ") == "phan mem"


def test_parse_keyword_list_deduplicates_accent_variants():
    parsed = parse_keyword_list("phần mềm, phan mem; camera\nMáy chủ")
    assert parsed == ["phần mềm", "camera", "Máy chủ"]


def test_match_rule_accent_insensitive_and_exclude():
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    rule = KeywordRule(
        id=1,
        name="IT",
        include_keywords=["phan mem", "camera"],
        exclude_keywords=["bao tri"],
        sources=[SourceId.MUASAMCONG],
        notice_types=[NoticeType.TBMT],
        days_back=7,
        enabled=True,
    )
    ok_tender = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB260001-00",
        title="Mua sắm Phần mềm quản lý bệnh viện",
        url="https://muasamcong.mof.gov.vn/detail/1",
        published_at=now - timedelta(days=2),
    )
    assert match_rule(ok_tender, rule, now=now) == ["phan mem"]

    excluded_tender = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB260002-00",
        title="Bảo trì phần mềm quản lý",
        url="https://muasamcong.mof.gov.vn/detail/2",
        published_at=now - timedelta(days=1),
    )
    assert match_rule(excluded_tender, rule, now=now) == []

    old_tender = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.TBMT,
        external_id="IB260003-00",
        title="Mua sắm phần mềm mới",
        url="https://muasamcong.mof.gov.vn/detail/3",
        published_at=now - timedelta(days=15),
    )
    assert match_rule(old_tender, rule, now=now) == []


def test_match_tender_against_multiple_rules():
    tender = RawTender(
        source=SourceId.MUASAMCONG,
        notice_type=NoticeType.KHLCNT,
        external_id="PL260001",
        title="Kế hoạch mua camera giám sát và máy chủ",
        url="https://muasamcong.mof.gov.vn/1",
    )
    rules = [
        KeywordRule(
            id=10,
            name="R1",
            include_keywords=["camera"],
            exclude_keywords=[],
            sources=[SourceId.MUASAMCONG],
            notice_types=[NoticeType.KHLCNT],
            days_back=0,
            enabled=True,
        ),
        KeywordRule(
            id=20,
            name="R2",
            include_keywords=["máy chủ", "camera"],
            exclude_keywords=[],
            sources=[SourceId.MUASAMCONG],
            notice_types=[NoticeType.KHLCNT],
            days_back=0,
            enabled=True,
        ),
    ]
    kws, rids = match_tender_against_rules(tender, rules)
    assert kws == ["camera", "máy chủ"]
    assert rids == [10, 20]
