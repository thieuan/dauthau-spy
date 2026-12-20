"""FastAPI application for dauthau-spy desktop web UI (muasamcong.mof.gov.vn)."""

from __future__ import annotations

import hashlib
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field

from dauthau_spy.db import Database
from dauthau_spy.exporter import export_tenders_csv, export_tenders_xlsx
from dauthau_spy.importer import (
    MAX_IMPORT_BYTES,
    _parse_date,
    _parse_notice_type,
    import_tenders_file,
)
from dauthau_spy.matcher import match_tender_against_rules, parse_keyword_list
from dauthau_spy.models import (
    NOTICE_TYPE_LABELS,
    SOURCE_META,
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    TenderStatus,
    sanitize_http_url,
)
from dauthau_spy.scanner import ScanAlreadyRunningError, ScanService

TEMPLATES_DIR = Path(__file__).parent / "templates"


class IngestItem(BaseModel):
    external_id: str = ""
    title: str = Field(..., min_length=1, max_length=1000)
    url: str = ""
    notice_type: str = "TBMT"
    buyer: str = ""
    price: str = ""
    published_at: str = ""
    closing_at: str = ""


class IngestPayload(BaseModel):
    items: list[IngestItem] = Field(default_factory=list, max_length=500)
    apply_rules: bool = True


def create_app(
    db_path: str | Path = "data/dauthau_spy.db",
    scan_service: ScanService | None = None,
) -> FastAPI:
    app = FastAPI(title="Đấu Thầu Spy — muasamcong.mof.gov.vn", docs_url="/api/docs")
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^(chrome-extension://[a-z]{32}|http://(127\.0\.0\.1|localhost)(:\d+)?)$"
        ),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    db = Database(db_path)
    scanner = scan_service or ScanService(db)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    app.state.db = db
    app.state.scanner = scanner

    def _base_context(request: Request, rules: list[KeywordRule]) -> dict[str, object]:
        active_rules = [r for r in rules if r.enabled]
        msc_connector = scanner.connectors.get(SourceId.MUASAMCONG)
        quick_links = msc_connector.build_quick_search_urls(active_rules) if msc_connector else []
        return {
            "request": request,
            "source_meta": SOURCE_META[SourceId.MUASAMCONG],
            "notice_type_labels": NOTICE_TYPE_LABELS,
            "all_notice_types": list(NoticeType),
            "stats": db.count_stats(),
            "quick_links": quick_links,
        }

    def _redirect(tab: str, flash: str = "", flash_kind: str = "info") -> RedirectResponse:
        params = {"tab": tab}
        if flash:
            params["flash"] = flash
            params["flash_kind"] = flash_kind
        return RedirectResponse(url=f"/?{urlencode(params)}", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        tab: str = Query(default=""),
        notice_type: str = Query(default=""),
        status: str = Query(default=""),
        q: str = Query(default=""),
        edit_rule_id: int | None = Query(default=None),
        flash: str = Query(default=""),
        flash_kind: str = Query(default="info"),
    ) -> HTMLResponse:
        rules = db.list_rules()
        tenders = db.list_tenders(
            source=SourceId.MUASAMCONG.value,
            notice_type=notice_type or None,
            status=status or None,
            q=q or None,
        )
        scan_runs = db.list_scan_runs(limit=20)
        latest_run = scan_runs[0] if scan_runs else None
        active_tab = tab or ("rules" if not rules else "results")
        editing_rule = db.get_rule(edit_rule_id) if edit_rule_id else None

        ctx = _base_context(request, rules)
        ctx.update(
            {
                "active_tab": active_tab,
                "rules": rules,
                "editing_rule": editing_rule,
                "tenders": tenders,
                "scan_runs": scan_runs,
                "latest_run": latest_run,
                "filter_notice_type": notice_type,
                "filter_status": status,
                "filter_q": q,
                "flash": flash,
                "flash_kind": flash_kind,
            }
        )
        return templates.TemplateResponse(request, "index.html", ctx)

    # --- Keyword Rules CRUD ---

    @app.post("/rules")
    async def save_rule(
        name: Annotated[str, Form()] = "",
        include_keywords: Annotated[str, Form()] = "",
        exclude_keywords: Annotated[str, Form()] = "",
        notice_types: Annotated[list[str] | None, Form()] = None,
        days_back: Annotated[int, Form()] = 7,
        enabled: Annotated[str | None, Form()] = None,
        rule_id: Annotated[str, Form()] = "",
    ) -> RedirectResponse:
        notice_types_in = notice_types or []
        inc_list = parse_keyword_list(include_keywords)
        if not inc_list:
            return _redirect("rules", "Vui lòng nhập ít nhất 1 từ khóa chính.", "error")

        exc_list = parse_keyword_list(exclude_keywords)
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
            sources=[SourceId.MUASAMCONG],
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
            f"Đã kiểm tra muasamcong.mof.gov.vn: tải {summary.total_fetched} tin, "
            f"khớp {summary.total_matched} tin ({summary.total_new} tin mới)."
        )
        return _redirect("results", msg, "info")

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
        default_notice_type: Annotated[str, Form()] = NoticeType.TBMT.value,
        apply_rules: Annotated[str | None, Form()] = None,
    ) -> RedirectResponse:
        try:
            nt = NoticeType(default_notice_type)
            content = await file.read(MAX_IMPORT_BYTES + 1)
            summary = import_tenders_file(
                db,
                filename=file.filename or "upload.csv",
                content=content,
                source=SourceId.MUASAMCONG,
                default_notice_type=nt,
                apply_rules=(apply_rules == "on"),
            )
        except (ValueError, zipfile.BadZipFile, InvalidFileException) as exc:
            return _redirect("import", f"Lỗi đọc file: {exc}", "error")
        return _redirect("results", summary.message, "success")

    # --- Local Browser Extension Ingest API ---

    @app.post("/api/ingest")
    async def ingest_from_extension(payload: IngestPayload) -> JSONResponse:
        """Accept visible TBMT/KHLCNT items synced by the user via local Chrome/Edge extension."""
        active_rules = db.list_rules(enabled_only=True) if payload.apply_rules else []
        matched = 0
        new_count = 0
        skipped = 0

        for item in payload.items:
            title = item.title.strip()
            if not title:
                skipped += 1
                continue
            safe_url = sanitize_http_url(item.url)
            ext_id = item.external_id.strip()
            if not ext_id:
                digest = hashlib.sha1(f"msc|{title}|{safe_url}".encode()).hexdigest()[:12]
                ext_id = f"MSC-{digest}"

            notice_type = _parse_notice_type(item.notice_type, NoticeType.TBMT)
            raw = RawTender(
                source=SourceId.MUASAMCONG,
                notice_type=notice_type,
                external_id=ext_id,
                title=title,
                url=safe_url,
                buyer=item.buyer.strip(),
                price=item.price.strip(),
                published_at=_parse_date(item.published_at),
                closing_at=_parse_date(item.closing_at),
            )

            if payload.apply_rules and active_rules:
                matched_kws, matched_rids = match_tender_against_rules(raw, active_rules)
                if not matched_kws:
                    skipped += 1
                    continue
            else:
                matched_kws, matched_rids = ["(Đồng bộ trình duyệt)"], []

            is_new, _ = db.upsert_tender(raw, matched_kws, matched_rids)
            matched += 1
            if is_new:
                new_count += 1

        return JSONResponse(
            {
                "status": "ok",
                "received": len(payload.items),
                "matched": matched,
                "new": new_count,
                "duplicate": matched - new_count,
                "skipped": skipped,
                "message": (
                    f"Đã nhận {len(payload.items)} tin: khớp {matched} "
                    f"({new_count} tin mới, {matched - new_count} trùng, {skipped} bỏ qua)."
                ),
            }
        )

    # --- Export CSV / Excel ---

    @app.get("/export/{fmt}")
    async def export_tenders(
        fmt: str,
        notice_type: str = Query(default=""),
        status: str = Query(default=""),
        q: str = Query(default=""),
    ) -> Response:
        tenders = db.list_tenders(
            source=SourceId.MUASAMCONG.value,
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
                headers={"Content-Disposition": f'attachment; filename="muasamcong_{stamp}.csv"'},
            )
        if fmt == "xlsx":
            data = export_tenders_xlsx(tenders)
            return Response(
                content=data,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="muasamcong_{stamp}.xlsx"'},
            )
        raise HTTPException(status_code=400, detail="Định dạng xuất không hợp lệ (csv hoặc xlsx).")

    # --- Health API ---

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "source": SourceId.MUASAMCONG.value, "stats": db.count_stats()})

    return app
