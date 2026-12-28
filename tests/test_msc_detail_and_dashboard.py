from fastapi.testclient import TestClient

from dauthau_spy.db import Database
from dauthau_spy.models import NoticeType, RawTender, SourceId, TenderDocument
from dauthau_spy.msc_detail import classify_tender, format_vnd, parse_hsmt_detail
from dauthau_spy.web.app import create_app


def test_classify_tender_and_format_vnd():
    assert classify_tender("Mua sắm thiết bị phòng STEM", "HH") == "equipment"
    assert classify_tender("Tổ chức giáo dục STEM cho học sinh", "PTV") == "teaching"
    assert classify_tender("Xây dựng nhà 2 tầng có phòng STEM", "XL") == "construction"
    assert classify_tender("Thuê dịch vụ thẩm định giá thiết bị", "TV") == "consulting"

    assert format_vnd(0) == ""
    assert "tỷ" in format_vnd(6_113_590_000)
    assert "tr" in format_vnd(500_000_000)


def test_parse_hsmt_detail_extracts_requirements_and_docs(tmp_path):
    db = Database(tmp_path / "hsmt.db")
    _, tid = db.upsert_tender(
        RawTender(
            source=SourceId.MUASAMCONG,
            notice_type=NoticeType.TBMT,
            external_id="IB2600638490-00",
            title="Gói thầu số 06: Mua sắm thiết bị phòng STEM",
            url="https://muasamcong.mof.gov.vn",
            invest_field="HH",
        ),
        ["STEM"],
        [],
    )
    tender = db.get_tender(tid)
    assert tender is not None

    tbmt_raw = {
        "bidPrice": [6_113_590_000.0],
        "numBidderJoin": 2,
        "numBidderTech": 1,
        "numClarifyReq": 1,
        "statusForNotify": "COMPLETED",
    }
    hsmt_data = {
        "bidoInvBiddingDTO": [
            {
                "formCode": "BD_EVAL_CRITERIA",
                "formValue": (
                    '{"averageRevenue":{"isChecked":true,"totalRevenueMin":8337000000,"revenueYear":3},'
                    '"contractExperience":{"isChecked":true,"experienceYear":2023,'
                    '"contractValue":"3.057.000.000 VND","similarProperties":"Thiết bị STEM"},'
                    '"historyContract":{"isChecked":true,"startYear":2023},'
                    '"taxObligations":{"isChecked":true},"productionCapacity":{"isChecked":true}}'
                ),
            },
            {
                "formCode": "BD.CG.02.0104",
                "formValue": '{"evalTechnical":"0","fileName2":{"fileId":"f1","fileName":"KT.pdf"}}',
            },
            {
                "formCode": "BD.CG.02.0113",
                "formValue": '{"method":"1"}',
            },
            {
                "formCode": "BD.CG.02.0095",
                "formValue": '{"isPersonnel":"1","Table":[{"role":"Kỹ sư"}]}',
            },
        ],
        "bidInvContractorOfflineDTO": {
            "decisionNo": "702/QĐ",
            "decisionFileId": "f2",
            "decisionFileName": "QD.pdf",
        },
    }

    req, docs = parse_hsmt_detail(tender, tbmt_raw=tbmt_raw, hsmt_data=hsmt_data)
    assert req.hsmt_status == "ok"
    assert req.bid_price == 6_113_590_000.0
    assert req.num_bidder_join == 2
    assert req.min_revenue_vnd == 8_337_000_000.0
    assert req.revenue_years == 3
    assert req.tax_obligations_req is True
    assert req.production_capacity_req is True
    assert req.personnel_req is True
    assert req.personnel_count == 1
    assert req.eval_technical == "Đạt / Không đạt"
    assert req.eval_financial == "Giá đánh giá"
    assert len(docs) == 2
    assert {d.file_id for d in docs} == {"f1", "f2"}


def test_dashboard_route_renders_and_filters(tmp_path):
    db_path = tmp_path / "dash.db"
    db = Database(db_path)
    _, tid = db.upsert_tender(
        RawTender(
            source=SourceId.MUASAMCONG,
            notice_type=NoticeType.TBMT,
            external_id="IB2600000001-00",
            title="Mua sắm thiết bị phòng STEM trường A",
            url="https://muasamcong.mof.gov.vn",
            invest_field="HH",
            prov_name="Thành phố Hà Nội",
        ),
        ["STEM"],
        [],
    )
    t = db.get_tender(tid)
    assert t is not None
    req, _ = parse_hsmt_detail(
        t,
        tbmt_raw={"bidPrice": [2_500_000_000.0], "numBidderJoin": 3},
        hsmt_data={"bidoInvBiddingDTO": [{"formCode": "BD_EVAL_CRITERIA", "formValue": "{}"}]},
    )
    db.upsert_tender_requirements(req)
    db.replace_tender_documents(
        tid,
        [TenderDocument(name="Ch5.pdf", section="Chương V", url="https://muasamcong.mof.gov.vn/f.pdf")],
    )

    client = TestClient(create_app(db_path=db_path, enable_background_alerts=False))
    resp = client.get("/dashboard?category=equipment&only_hsmt=1")
    assert resp.status_code == 200
    assert "IB2600000001" in resp.text
    assert "2,50 tỷ" in resp.text

    empty_resp = client.get("/dashboard?category=consulting")
    assert empty_resp.status_code == 200
    assert "Không tìm thấy gói thầu" in empty_resp.text


def test_dashboard_aggregations_respect_active_filters(tmp_path):
    db_path = tmp_path / "dash_filter.db"
    db = Database(db_path)

    _, tid_hh = db.upsert_tender(
        RawTender(
            source=SourceId.MUASAMCONG,
            notice_type=NoticeType.TBMT,
            external_id="IB2600000010-00",
            title="Mua sắm thiết bị phòng STEM",
            url="https://muasamcong.mof.gov.vn",
            invest_field="HH",
            prov_name="Thành phố Hà Nội",
        ),
        ["STEM"],
        [],
    )
    _, tid_ptv = db.upsert_tender(
        RawTender(
            source=SourceId.MUASAMCONG,
            notice_type=NoticeType.TBMT,
            external_id="IB2600000020-00",
            title="Tổ chức giảng dạy STEM",
            url="https://muasamcong.mof.gov.vn",
            invest_field="PTV",
            prov_name="TP. Hồ Chí Minh",
        ),
        ["STEM"],
        [],
    )
    t_hh, t_ptv = db.get_tender(tid_hh), db.get_tender(tid_ptv)
    assert t_hh is not None and t_ptv is not None

    req_hh, _ = parse_hsmt_detail(
        t_hh,
        tbmt_raw={"bidPrice": [6_000_000_000.0], "numBidderJoin": 2},
        hsmt_data={"bidoInvBiddingDTO": [{"formCode": "BD_EVAL_CRITERIA", "formValue": "{}"}]},
    )
    req_ptv, _ = parse_hsmt_detail(
        t_ptv,
        tbmt_raw={"bidPrice": [1_000_000_000.0], "numBidderJoin": 4},
        hsmt_data=None,
    )
    db.upsert_tender_requirements(req_hh)
    db.upsert_tender_requirements(req_ptv)

    from dauthau_spy.web.dashboard import build_dashboard_context

    all_ctx = build_dashboard_context(db)
    assert all_ctx["kpis"]["total_tenders"] == 2
    assert all_ctx["kpis"]["total_price_label"] == "7,00 tỷ đ"
    assert all_ctx["kpis"]["hsmt_ok_count"] == 1
    assert all_ctx["kpis"]["avg_bidders"] == 3.0

    hh_ctx = build_dashboard_context(db, invest_field="HH")
    assert hh_ctx["has_active_filter"] is True
    assert hh_ctx["total_all_tenders"] == 2
    assert hh_ctx["kpis"]["total_tenders"] == 1
    assert hh_ctx["kpis"]["total_price_label"] == "6,00 tỷ đ"
    assert hh_ctx["kpis"]["hsmt_ok_count"] == 1
    assert hh_ctx["kpis"]["avg_bidders"] == 2.0
    assert len(hh_ctx["cat_list"]) == 1
    assert hh_ctx["cat_list"][0]["key"] == "equipment"
    assert "TP. Hồ Chí Minh" in hh_ctx["all_provs"]

    ptv_ctx = build_dashboard_context(db, invest_field="PTV")
    assert ptv_ctx["kpis"]["total_tenders"] == 1
    assert ptv_ctx["kpis"]["total_price_label"] == "1,00 tỷ đ"
    assert ptv_ctx["kpis"]["hsmt_ok_count"] == 0
    assert ptv_ctx["kpis"]["avg_bidders"] == 4.0
