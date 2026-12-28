from datetime import UTC, datetime

from dauthau_spy.connectors.muasamcong import (
    MSC_MAX_PAGE_SIZE,
    build_search_payload,
    normalize_msc_item,
    parse_msc_date,
)
from dauthau_spy.models import NoticeType, SourceId


def test_parse_msc_date_treats_naive_iso_as_utc():
    dt = parse_msc_date("2026-12-17T17:20:53.591")
    assert dt is not None
    assert dt.tzinfo == UTC
    assert dt.year == 2026 and dt.month == 12 and dt.day == 17


def test_build_search_payload_clamps_page_size_and_sets_filters():
    payload = build_search_payload(
        keyword="STEM",
        notice_type=NoticeType.TBMT,
        page_size=50,
        days_back=7,
        now=datetime(2026, 12, 28, 8, 0, tzinfo=UTC),
    )
    assert len(payload) == 1
    assert payload[0]["pageSize"] == MSC_MAX_PAGE_SIZE
    query = payload[0]["query"][0]
    assert query["keyWord"] == "STEM"
    assert query["index"] == "es-contractor-selection"
    field_names = [f["fieldName"] for f in query["filters"]]
    assert "type" in field_names
    assert "caseKHKQ" in field_names
    assert "publicDate" in field_names


def test_normalize_msc_item_tbmt_and_ycbg():
    raw_tbmt = {
        "id": "notify-id-1",
        "notifyNo": "IB2600638490",
        "notifyVersion": "00",
        "bidName": ["Mua sắm thiết bị phòng STEM"],
        "investorName": "BQLDA xã Chuyên Mỹ",
        "investField": ["HH"],
        "bidForm": "DTRR",
        "planNo": "PL2600111222",
        "publicDate": "2026-12-17T17:20:53.591",
        "bidCloseDate": "2026-12-26T10:00:00",
        "locations": [{"provCode": "01", "provName": "Thành phố Hà Nội", "districtName": "Phú Xuyên"}],
    }
    t = normalize_msc_item(raw_tbmt, notice_type=NoticeType.TBMT)
    assert t.source == SourceId.MUASAMCONG
    assert t.notice_type == NoticeType.TBMT
    assert t.external_id == "IB2600638490-00"
    assert t.title == "Mua sắm thiết bị phòng STEM"
    assert t.invest_field == "HH"
    assert t.prov_code == "01"
    assert len(t.locations) == 1
    assert "detail-v2" in t.url

    raw_ycbg = {
        "id": "ycbg-1",
        "notifyNo": "RQ26000001",
        "notifyVersion": "00",
        "name": "Báo giá bộ KIT STEM",
        "investorName": "Trường THCS A",
        "bidForm": "HHDVK",
    }
    q = normalize_msc_item(raw_ycbg, notice_type=NoticeType.YCBG)
    assert q.notice_type == NoticeType.YCBG
    assert q.title == "Báo giá bộ KIT STEM"
    assert "es-ycbg" in q.url
