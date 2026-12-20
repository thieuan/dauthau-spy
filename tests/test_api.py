from fastapi.testclient import TestClient

from dauthau_spy.connectors.base import BaseConnector, FetchOutcome
from dauthau_spy.db import Database
from dauthau_spy.models import KeywordRule, SourceId, SourceScanStatus
from dauthau_spy.scanner import ScanService
from dauthau_spy.web.app import create_app


class _StubBlockedMscConnector(BaseConnector):
    source_id = SourceId.MUASAMCONG

    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        return [{"keyword": "phần mềm", "url": "https://muasamcong.mof.gov.vn/web/guest/contractor-selection"}]

    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        return FetchOutcome(
            status=SourceScanStatus.BLOCKED_BOT_PROTECTION,
            message="Blocked by reCAPTCHA",
            quick_search_urls=self.build_quick_search_urls(rules),
        )


def test_full_muasamcong_and_extension_ingest_workflow(tmp_path):
    db_path = tmp_path / "app.db"
    db = Database(db_path)
    scanner = ScanService(db, connectors={SourceId.MUASAMCONG: _StubBlockedMscConnector()})
    app = create_app(db_path=db_path, scan_service=scanner)
    client = TestClient(app)

    # 1. Health check
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["source"] == "muasamcong"

    # 2. Add keyword rule via form
    resp = client.post(
        "/rules",
        data={
            "name": "Phần mềm",
            "include_keywords": "phan mem",
            "exclude_keywords": "bao tri",
            "notice_types": ["TBMT", "KHLCNT"],
            "days_back": "0",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Phần mềm" in resp.text

    # 3. Extension ingests visible items from muasamcong.mof.gov.vn
    ext_origin = "chrome-extension://abcdefghijklmnopqrstuvwxyzabcdef"
    ingest_resp = client.post(
        "/api/ingest",
        headers={"Origin": ext_origin},
        json={
            "apply_rules": True,
            "items": [
                {
                    "external_id": "IB26000777-00",
                    "title": "Cung cấp Phần mềm quản lý hồ sơ",
                    "url": "https://muasamcong.mof.gov.vn/web/guest/contractor-selection?id=777",
                    "notice_type": "TBMT",
                    "buyer": "Sở Nội vụ",
                    "price": "1.500.000.000 VNĐ",
                    "published_at": "20/12/2026 - 09:15",
                    "closing_at": "30/12/2026 - 14:00",
                },
                {
                    "external_id": "IB26000778-00",
                    "title": "Bảo trì phần mềm cũ",
                    "url": "https://muasamcong.mof.gov.vn/web/guest/contractor-selection?id=778",
                    "notice_type": "TBMT",
                },
                {
                    "external_id": "PL26000779",
                    "title": "Kế hoạch mua bàn ghế",
                    "url": "javascript:alert(1)",
                    "notice_type": "KHLCNT",
                },
            ],
        },
    )
    assert ingest_resp.status_code == 200
    assert ingest_resp.headers.get("access-control-allow-origin") == ext_origin
    body = ingest_resp.json()
    assert body["received"] == 3
    assert body["matched"] == 1
    assert body["new"] == 1
    assert body["skipped"] == 2

    # 4. Duplicate ingest merges cleanly without creating duplicate row
    dup_resp = client.post(
        "/api/ingest",
        json={
            "apply_rules": True,
            "items": [
                {
                    "external_id": "IB26000777-00",
                    "title": "Cung cấp Phần mềm quản lý hồ sơ",
                    "url": "https://muasamcong.mof.gov.vn/web/guest/contractor-selection?id=777",
                    "notice_type": "TBMT",
                }
            ],
        },
    )
    assert dup_resp.json()["new"] == 0
    assert dup_resp.json()["duplicate"] == 1

    # 5. Results page shows synced item in both table and kanban views
    res_page = client.get("/?tab=results&view=table")
    assert res_page.status_code == 200
    assert "IB26000777-00" in res_page.text

    kanban_page = client.get("/?tab=results&view=kanban")
    assert kanban_page.status_code == 200
    assert "IB26000777-00" in kanban_page.text

    # 5b. Update tender workspace (stage + notes + checklist) and settings
    tid = db.list_tenders()[0].id
    ws_resp = client.post(
        f"/tenders/{tid}/workspace",
        data={"stage": "preparing", "notes": "Đã liên hệ NCC", "checklist_done": ["0", "1"]},
        follow_redirects=True,
    )
    assert ws_resp.status_code == 200
    updated = db.get_tender(tid)
    assert updated is not None
    assert updated.notes == "Đã liên hệ NCC"
    assert sum(1 for c in updated.checklist if c.done) == 2

    cfg_resp = client.post(
        "/settings",
        data={
            "min_price_million": "500",
            "max_price_million": "10000",
            "preferred_provinces": "Hà Nội, Hải Phòng",
            "min_days_left": "5",
            "telegram_bot_token": "999:secret-token",
            "telegram_chat_id": "-100999",
            "telegram_enabled": "on",
        },
        follow_redirects=True,
    )
    assert cfg_resp.status_code == 200
    # Security: raw bot token must never be echoed back into HTML
    assert "999:secret-token" not in cfg_resp.text

    # 6. Export CSV and XLSX
    csv_resp = client.get("/export/csv")
    assert csv_resp.status_code == 200
    assert "IB26000777-00" in csv_resp.content.decode("utf-8-sig")

    xlsx_resp = client.get("/export/xlsx")
    assert xlsx_resp.status_code == 200
    assert xlsx_resp.content[:2] == b"PK"

    # 7. Corrupt xlsx upload returns clean flash redirect (not 500)
    corrupt_resp = client.post(
        "/import",
        files={"file": ("broken.xlsx", b"not-a-valid-zip", "application/octet-stream")},
        data={"default_notice_type": "TBMT", "apply_rules": "on"},
        follow_redirects=False,
    )
    assert corrupt_resp.status_code == 303
    assert "flash_kind=error" in corrupt_resp.headers["location"]
