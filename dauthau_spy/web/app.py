"""FastAPI application for dauthau-spy desktop web UI."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from dauthau_spy.connectors import default_connectors
from dauthau_spy.db import Database
from dauthau_spy.exporter import export_tenders_csv, export_tenders_xlsx
from dauthau_spy.importer import import_tenders_file
from dauthau_spy.matcher import parse_keyword_list
from dauthau_spy.models import (
    NOTICE_TYPE_LABELS,
    SOURCE_META,
    KeywordRule,
    NoticeType,
    SourceId,
    TenderStatus,
)
from dauthau_spy.scanner import ScanAlreadyRunningError, ScanService

TEMPLATES_DIR = Path(__file__).parent / "templates"


def create_app(
    db_path: str | Path = "data/dauthau_spy.db",
    scan_service: ScanService | None = None,
) -> FastAPI:
    app = FastAPI(title="Đấu Thầu Spy — Phase 1", docs_url="/api/docs")
    db = Database(db_path)
    scanner = scan_service or ScanService(db)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    # Expose state for tests and launcher
    app.state.db = db
    app.state.scanner = scanner

    def _base_context(request: Request) -> dict[str, object]:
        rules = db.list_rules()
        active_rules = [r for r in rules if r.enabled]
        connectors = default_connectors()
        quick_links = {
            src: connectors[src].build_quick_search_urls(active_rules)
            for src in SourceId
        }
        return {
            "request": request,
            "sources_meta": SOURCE_META,
            "notice_type_labels": NOTICE_TYPE_LABELS,
            "all_sources": list(SourceId),
            "all_notice_types": list(NoticeType),
            "stats": db.count_stats(),
            "quick_links": quick_links,
        }

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        tab: str = Query(default=""),
        source: str = Query(default=""),
        notice_type: str = Query(default=""),
        status: str = Query(default=""),
        q: str = Query(default=""),
        edit_rule_id: int | None = Query(default=None),
        flash: str = Query(default=""),
        flash_kind: str = Query(default="info"),
    ) -> HTMLResponse:
        rules = db.list_rules()
        tenders = db.list_tenders(
            source=source or None,
            notice_type=notice_type or None,
            status=status or None,
            q=q or None,
        )
        scan_runs = db.list_scan_runs(limit=20)
        latest_run = scan_runs[0] if scan_runs else None
        active_tab = tab or ("rules" if not rules else "results")
        editing_rule = db.get_rule(edit_rule_id) if edit_rule_id else None

        ctx = _base_context(request)
        ctx.update(
            {
                "active_tab": active_tab,
                "rules": rules,
                "editing_rule": editing_rule,
                "tenders": tenders,
                "scan_runs": scan_runs,
                "latest_run": latest_run,
                "filter_source": source,
                "filter_notice_type": notice_type,
                "filter_status": status,
                "filter_q": q,
                "flash": flash,
                "flash_kind": flash_kind,
            }
        )
        return templates.TemplateResponse(request, "index.html", ctx)

    def _redirect(tab: str, flash: str = "", flash_kind: str = "info") -> RedirectResponse:
        params = {"tab": tab}
        if flash:
            params["flash"] = flash
            params["flash_kind"] = flash_kind
        return RedirectResponse(url=f"/?{urlencode(params)}", status_code=303)

    # --- Keyword Rules CRUD ---

    @app.post("/rules")
    async def save_rule(
        name: Annotated[str, Form()] = "",
        include_keywords: Annotated[str, Form()] = "",
        exclude_keywords: Annotated[str, Form()] = "",
        sources: Annotated[list[str] | None, Form()] = None,
        notice_types: Annotated[list[str] | None, Form()] = None,
        days_back: Annotated[int, Form()] = 7,
        enabled: Annotated[str | None, Form()] = None,
        rule_id: Annotated[str, Form()] = "",
    ) -> RedirectResponse:
        sources_in = sources or []
        notice_types_in = notice_types or []
        inc_list = parse_keyword_list(include_keywords)
        if not inc_list:
            return _redirect("rules", "Vui lòng nhập ít nhất 1 từ khóa chính.", "error")

        exc_list = parse_keyword_list(exclude_keywords)
        selected_sources = [SourceId(s) for s in sources_in if s in {x.value for x in SourceId}]
        if not selected_sources:
            selected_sources = list(SourceId)

        selected_types = [
            NoticeType(t) for t in notice_types_in if t in {x.value for x in NoticeType}
        ]
        if not selected_types:
            selected_types = list(NoticeType)

        rule_name = name.strip() or ", ".join(inc_list[:3])
        rule = KeywordRule(
            id=int(rule_id) if rule_id.isdigit() else None,
            name=rule_name,
            include_keywords=inc_list,
            exclude_keywords=exc_list,
            sources=selected_sources,
            notice_types=selected_types,
            days_back=max(0, min(365, days_back)),
            enabled=(enabled == "on") if rule_id.isdigit() else True,
        )

        if rule.id is not None:
            db.update_rule(rule.id, rule)
            msg = "Đã cập nhật bộ lọc từ khóa."
        else:
            db.create_rule(rule)
            msg = "Đã thêm bộ lọc từ khóa mới."

        return _redirect("rules", msg, "success")

    @app.post("/rules/{rule_id}/toggle")
    async def toggle_rule(rule_id: int) -> RedirectResponse:
        if db.toggle_rule(rule_id) is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bộ lọc.")
        return _redirect("rules")

    @app.post("/rules/{rule_id}/delete")
    async def delete_rule(rule_id: int) -> RedirectResponse:
        db.delete_rule(rule_id)
        return _redirect("rules", "Đã xoá bộ lọc từ khóa.", "info")

    # --- Manual Scan ---

    @app.post("/scan")
    async def run_scan() -> RedirectResponse:
        try:
            summary = await scanner.run_scan()
        except ScanAlreadyRunningError as exc:
            return _redirect("results", str(exc), "error")
        msg = (
            f"Quét xong: tải {summary.total_fetched} tin, "
            f"khớp {summary.total_matched} tin ({summary.total_new} tin mới)."
        )
        return _redirect("results", msg, "success")

    # --- Tender status actions ---

    @app.post("/tenders/{tender_id}/toggle-status")
    async def toggle_tender_status(
        tender_id: int,
        current_status: Annotated[str, Form()] = "new",
    ) -> RedirectResponse:
        new_status = TenderStatus.SEEN if current_status == "new" else TenderStatus.NEW
        db.set_tender_status(tender_id, new_status)
        return _redirect("results")

    @app.post("/tenders/mark-all-seen")
    async def mark_all_seen() -> RedirectResponse:
        updated = db.mark_all_seen()
        return _redirect("results", f"Đã đánh dấu {updated} tin là đã xem.", "info")

    # --- Import CSV / Excel ---

    @app.post("/import")
    async def import_file(
        file: Annotated[UploadFile, File(...)],
        source: Annotated[str, Form()] = SourceId.MUASAMCONG.value,
        default_notice_type: Annotated[str, Form()] = NoticeType.TBMT.value,
        apply_rules: Annotated[str | None, Form()] = None,
    ) -> RedirectResponse:
        try:
            src_id = SourceId(source)
            nt = NoticeType(default_notice_type)
            content = await file.read()
            summary = import_tenders_file(
                db,
                filename=file.filename or "upload.csv",
                content=content,
                source=src_id,
                default_notice_type=nt,
                apply_rules=(apply_rules == "on"),
            )
        except ValueError as exc:
            return _redirect("import", str(exc), "error")
        return _redirect("results", summary.message, "success")

    # --- Export CSV / Excel ---

    @app.get("/export/{fmt}")
    async def export_tenders(
        fmt: str,
        source: str = Query(default=""),
        notice_type: str = Query(default=""),
        status: str = Query(default=""),
        q: str = Query(default=""),
    ) -> Response:
        tenders = db.list_tenders(
            source=source or None,
            notice_type=notice_type or None,
            status=status or None,
            q=q or None,
            limit=5000,
        )
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M")
        if fmt == "csv":
            data = export_tenders_csv(tenders)
            return Response(
                content=data,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="dauthau_spy_{stamp}.csv"'},
            )
        if fmt == "xlsx":
            data = export_tenders_xlsx(tenders)
            return Response(
                content=data,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="dauthau_spy_{stamp}.xlsx"'},
            )
        raise HTTPException(status_code=400, detail="Định dạng xuất không hợp lệ (csv hoặc xlsx).")

    # --- Lightweight JSON health/status API ---

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "stats": db.count_stats()})

    return app
