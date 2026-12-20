from datetime import UTC, datetime

from fastapi.testclient import TestClient

from dauthau_spy.connectors.base import BaseConnector, FetchOutcome
from dauthau_spy.db import Database
from dauthau_spy.models import KeywordRule, NoticeType, RawTender, SourceId, SourceScanStatus
from dauthau_spy.scanner import ScanService
from dauthau_spy.web.app import create_app


class _StubOkConnector(BaseConnector):
    source_id = SourceId.TAISANCONG

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        return [{"keyword": "xe", "url": "https://taisancong.vn/tim-kiem?keyword=xe"}]

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        return FetchOutcome(
            status=SourceScanStatus.OK,
            message="Stub OK",
            items=[
                RawTender(
                    source=SourceId.TAISANCONG,
                    notice_type=NoticeType.DAU_GIA,
                    external_id="TSC-777",
                    title="Thông báo đấu giá xe ô tô chuyên dụng",
                    url="https://taisancong.vn/xe-777.html",
                    buyer="Cục Quản lý công sản",
                    price="300.000.000 đồng",
                    published_at=datetime.now(UTC),
                )
            ],
            quick_search_urls=self.build_quick_search_urls(rules),
        )


class _StubBlockedConnector(BaseConnector):
    def __init__(self, source_id: SourceId) -> None:
        self.source_id = source_id

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        return [{"keyword": "xe", "url": "https://dauthau.info/"}]

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        return FetchOutcome(
            status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
            message="Blocked by challenge",
            quick_search_urls=self.build_quick_search_urls(rules),
        )


def test_full_web_workflow(tmp_path):
    db_path = tmp_path / "app.db"
    db = Database(db_path)
    scanner = ScanService(
        db,
        connectors={
            SourceId.TAISANCONG: _StubOkConnector(),
            SourceId.MUASAMCONG: _StubBlockedConnector(SourceId.MUASAMCONG),
            SourceId.DAUTHAU_INFO: _StubBlockedConnector(SourceId.DAUTHAU_INFO),
        },
    )
    app = create_app(db_path=db_path, scan_service=scanner)
    client = TestClient(app)

    # 1. Health check
    assert client.get("/api/health").json()["status"] == "ok"

    # 2. Add keyword rule via form
    resp = client.post(
        "/rules",
        data={
            "name": "Xe công",
            "include_keywords": "xe o to",
            "exclude_keywords": "xe may",
            "sources": ["taisancong", "muasamcong", "dauthau_info"],
            "notice_types": ["DAU_GIA", "TBMT"],
            "days_back": "7",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Xe công" in resp.text

    # 3. Trigger manual scan
    scan_resp = client.post("/scan", follow_redirects=True)
    assert scan_resp.status_code == 200
    assert "TSC-777" in scan_resp.text
    assert "Cần mở trình duyệt" in scan_resp.text

    # 4. Export CSV and XLSX
    csv_resp = client.get("/export/csv")
    assert csv_resp.status_code == 200
    assert "TSC-777" in csv_resp.content.decode("utf-8-sig")

    xlsx_resp = client.get("/export/xlsx")
    assert xlsx_resp.status_code == 200
    assert xlsx_resp.content[:2] == b"PK"

    # 5. Mark all seen
    seen_resp = client.post("/tenders/mark-all-seen", follow_redirects=True)
    assert seen_resp.status_code == 200
    assert client.get("/api/health").json()["stats"]["tenders_new"] == 0
