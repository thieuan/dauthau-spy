"""FastAPI application for dauthau-spy (Phase 2: Radar, Pipeline & Telegram Alerts)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import zipfile
from collections.abc import AsyncIterator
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

from dauthau_spy.alerts import check_and_send_deadline_alerts, send_telegram_message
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
    ACTIVE_RADAR_STAGES,
    DEFAULT_CHECKLIST_ITEMS,
    NOTICE_TYPE_LABELS,
    SOURCE_META,
    STAGE_LABELS,
    AppSettings,
    ChecklistItem,
    KeywordRule,
    NoticeType,
    RawTender,
    SourceId,
    TenderStatus,
    parse_tender_status,
    sanitize_http_url,
)
from dauthau_spy.scanner import ScanAlreadyRunningError, ScanService
from dauthau_spy.scoring import compute_deadline_info, score_tender
from dauthau_spy.web.dashboard import build_dashboard_context

TEMPLATES_DIR = Path(__file__).parent / "templates"


class IngestItem(BaseModel):
    external_id: str = Field(default="", max_length=120)
    title: str = Field(..., min_length=1, max_length=1000)
    url: str = Field(default="", max_length=2000)
    notice_type: str = Field(default="TBMT", max_length=40)
    buyer: str = Field(default="", max_length=500)
    price: str = Field(default="", max_length=120)
    location: str = Field(default="", max_length=300)
    field_name: str = Field(default="", max_length=200)
    published_at: str = Field(default="", max_length=80)
    closing_at: str = Field(default="", max_length=80)
    # Optional MSC fields
    msc_id: str = Field(default="", max_length=120)
    notify_no: str = Field(default="", max_length=120)
    notify_version: str = Field(default="", max_length=20)
    investor_name: str = Field(default="", max_length=500)
    investor_code: str = Field(default="", max_length=120)
    procuring_entity_name: str = Field(default="", max_length=500)
    plan_no: str = Field(default="", max_length=120)
    plan_type: str = Field(default="", max_length=80)
    plan_url: str = Field(default="", max_length=2000)
    invest_field: str = Field(default="", max_length=80)
    bid_form: str = Field(default="", max_length=80)
    bid_mode: str = Field(default="", max_length=80)
    process_apply: str = Field(default="", max_length=80)
    msc_status: str = Field(default="", max_length=80)
    is_internet: str = Field(default="", max_length=20)
    prov_code: str = Field(default="", max_length=40)
    prov_name: str = Field(default="", max_length=300)
    bid_open_at: str = Field(default="", max_length=80)


class IngestPayload(BaseModel):
    items: list[IngestItem] = Field(default_factory=list, max_length=500)
    apply_rules: bool = False


def create_app(
    db_path: str | Path = "data/dauthau_spy.db",
    scan_service: ScanService | None = None,
    enable_background_alerts: bool = True,
) -> FastAPI:
    db = Database(db_path)
    scanner = scan_service or ScanService(db)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if enable_background_alerts:
            async def _alert_loop() -> None:
                while True:
                    await asyncio.sleep(900)  # Check every 15 minutes
                    with contextlib.suppress(Exception):
                        await check_and_send_deadline_alerts(db)

            task = asyncio.create_task(_alert_loop())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="Đấu Thầu Spy — Radar & Pipeline (muasamcong.mof.gov.vn)",
        docs_url="/api/docs",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^(chrome-extension://[a-z]{32}|http://(127\.0\.0\.1|localhost)(:\d+)?)$"
        ),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    app.state.db = db
    app.state.scanner = scanner

    def _redirect(tab: str, flash: str = "", flash_kind: str = "info", **extra: str) -> RedirectResponse:
        params: dict[str, str] = {"tab": tab}
        for k, v in extra.items():
            if v:
                params[k] = v
        if flash:
            params["flash"] = flash
            params["flash_kind"] = flash_kind
        return RedirectResponse(url=f"/?{urlencode(params)}", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        tab: str = Query(default=""),
        view: str = Query(default="table"),
        notice_type: str = Query(default=""),
        status: str = Query(default=""),
        q: str = Query(default=""),
        edit_rule_id: int | None = Query(default=None),
        detail_id: int | None = Query(default=None),
        flash: str = Query(default=""),
        flash_kind: str = Query(default="info"),
    ) -> HTMLResponse:
        rules = db.list_rules()
        settings = db.get_settings()
        tenders = db.list_tenders(
            source=SourceId.MUASAMCONG.value,
            notice_type=notice_type or None,
            status=status or None,
            q=q or None,
        )

        # Compute Match Score + Deadline Info for every visible tender
        enriched: list[dict[str, object]] = []
        radar_urgent: list[dict[str, object]] = []
        kanban_cols: dict[TenderStatus, list[dict[str, object]]] = {st: [] for st in TenderStatus}

        for t in tenders:
            ms = score_tender(t, settings)
            dl = compute_deadline_info(t.closing_at)
            done_cnt = sum(1 for c in t.checklist if c.done)
            total_cl = len(t.checklist) or 1
            row_vm = {
                "tender": t,
                "score": ms,
                "deadline": dl,
                "checklist_done": done_cnt,
                "checklist_total": len(t.checklist),
                "checklist_pct": int((done_cnt / total_cl) * 100),
            }
            enriched.append(row_vm)
            kanban_cols[t.status].append(row_vm)
            if t.status in ACTIVE_RADAR_STAGES and dl.urgency in {"critical", "warning"}:
                radar_urgent.append(row_vm)

        radar_urgent.sort(key=lambda x: x["deadline"].hours_left or 9999)  # type: ignore[union-attr]
        enriched.sort(
            key=lambda x: (
                0 if x["tender"].status == TenderStatus.NEW else 1,  # type: ignore[union-attr]
                -x["score"].total,  # type: ignore[union-attr]
            )
        )

        detail_vm = None
        if detail_id is not None:
            dt_rec = db.get_tender(detail_id)
            if dt_rec is not None:
                detail_vm = {
                    "tender": dt_rec,
                    "score": score_tender(dt_rec, settings),
                    "deadline": compute_deadline_info(dt_rec.closing_at),
                }

        active_rules = [r for r in rules if r.enabled]
        msc_connector = scanner.connectors.get(SourceId.MUASAMCONG)
        quick_links = msc_connector.build_quick_search_urls(active_rules) if msc_connector else []
        active_tab = tab or ("rules" if not rules and not tenders else "results")
        editing_rule = db.get_rule(edit_rule_id) if edit_rule_id else None

        ctx = {
            "request": request,
            "source_meta": SOURCE_META[SourceId.MUASAMCONG],
            "notice_type_labels": NOTICE_TYPE_LABELS,
            "all_notice_types": list(NoticeType),
            "all_stages": list(TenderStatus),
            "stage_labels": STAGE_LABELS,
            "kanban_stages": [
                TenderStatus.NEW,
                TenderStatus.EVALUATING,
                TenderStatus.PREPARING,
                TenderStatus.SUBMITTED,
                TenderStatus.WON,
                TenderStatus.LOST,
            ],
            "stats": db.count_stats(),
            "quick_links": quick_links,
            "active_tab": active_tab,
            "view_mode": "kanban" if view == "kanban" else "table",
            "rules": rules,
            "editing_rule": editing_rule,
            "enriched_tenders": enriched,
            "kanban_cols": kanban_cols,
            "radar_urgent": radar_urgent,
            "detail_vm": detail_vm,
            "settings": settings,
            "has_telegram_token": bool(settings.telegram_bot_token),
            "filter_notice_type": notice_type,
            "filter_status": status,
            "filter_q": q,
            "flash": flash,
            "flash_kind": flash_kind,
        }
        return templates.TemplateResponse(request, "index.html", ctx)

    # --- Dashboard: Classification & Bidding Requirements ---

    @app.get("/dashboard", response_class=HTMLResponse)
    async def dashboard(
        request: Request,
        category: str = Query(default=""),
        invest_field: str = Query(default=""),
        prov: str = Query(default=""),
        only_hsmt: str = Query(default=""),
        q: str = Query(default=""),
    ) -> HTMLResponse:
        ctx = build_dashboard_context(
            db,
            category=category,
            invest_field=invest_field,
            prov=prov,
            only_hsmt=only_hsmt,
            q=q,
        )
        ctx["request"] = request
        return templates.TemplateResponse(request, "dashboard.html", ctx)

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

    # --- Pipeline Stage, Notes & Checklist ---

    @app.post("/tenders/{tender_id}/stage")
    async def update_tender_stage(
        tender_id: int,
        stage: Annotated[str, Form()],
        view: Annotated[str, Form()] = "table",
    ) -> RedirectResponse:
        new_status = parse_tender_status(stage)
        db.set_tender_status(tender_id, new_status)
        return _redirect("results", view=view)

    @app.post("/tenders/{tender_id}/workspace")
    async def update_tender_workspace(
        tender_id: int,
        stage: Annotated[str, Form()] = "evaluating",
        notes: Annotated[str, Form()] = "",
        checklist_done: Annotated[list[str] | None, Form()] = None,
        view: Annotated[str, Form()] = "table",
    ) -> RedirectResponse:
        existing = db.get_tender(tender_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy gói thầu.")

        done_indices = {int(i) for i in (checklist_done or []) if i.isdigit()}
        base_labels = [c.label for c in existing.checklist] or DEFAULT_CHECKLIST_ITEMS
        new_checklist = [
            ChecklistItem(label=lbl, done=(idx in done_indices))
            for idx, lbl in enumerate(base_labels)
        ]
        db.update_tender_workspace(
            tender_id,
            status=parse_tender_status(stage),
            notes=notes,
            checklist=new_checklist,
        )
        return _redirect(
            "results",
            "Đã lưu tiến độ & ghi chú gói thầu.",
            "success",
            view=view,
            detail_id=str(tender_id),
        )

    @app.post("/tenders/mark-all-seen")
    async def mark_all_seen() -> RedirectResponse:
        updated = db.mark_all_seen()
        return _redirect("results", f"Đã chuyển {updated} tin Mới sang Thẩm định.", "info")

    # --- Settings (Scoring & Telegram Alerts) ---

    @app.post("/settings")
    async def save_settings(
        min_price_million: Annotated[str, Form()] = "0",
        max_price_million: Annotated[str, Form()] = "0",
        preferred_provinces: Annotated[str, Form()] = "",
        min_days_left: Annotated[int, Form()] = 5,
        telegram_bot_token: Annotated[str, Form()] = "",
        telegram_chat_id: Annotated[str, Form()] = "",
        telegram_enabled: Annotated[str | None, Form()] = None,
    ) -> RedirectResponse:
        current = db.get_settings()

        def _parse_mil(val: str) -> int:
            cleaned = val.strip().replace(",", ".").replace(" ", "")
            try:
                return max(0, int(float(cleaned) * 1_000_000))
            except ValueError:
                return 0

        token_to_save = telegram_bot_token.strip() or current.telegram_bot_token
        updated = AppSettings(
            min_price_vnd=_parse_mil(min_price_million),
            max_price_vnd=_parse_mil(max_price_million),
            preferred_provinces=parse_keyword_list(preferred_provinces),
            min_days_left=max(0, min(90, min_days_left)),
            telegram_bot_token=token_to_save,
            telegram_chat_id=telegram_chat_id.strip(),
            telegram_enabled=(telegram_enabled == "on"),
        )
        db.save_settings(updated)
        return _redirect("settings", "Đã lưu cấu hình Radar & Telegram.", "success")

    @app.post("/settings/test-telegram")
    async def test_telegram() -> RedirectResponse:
        settings = db.get_settings()
        ok, msg = await send_telegram_message(
            settings.telegram_bot_token,
            settings.telegram_chat_id,
            "✅ Đấu Thầu Spy đã kết nối Telegram thành công! "
            "Bạn sẽ nhận cảnh báo khi gói thầu sắp đóng thầu (≤ 3 ngày / ≤ 24h).",
        )
        return _redirect("settings", msg, "success" if ok else "error")

    @app.post("/settings/run-alerts")
    async def run_alerts_now() -> RedirectResponse:
        sent, msg = await check_and_send_deadline_alerts(db)
        return _redirect("settings", msg, "success" if sent > 0 else "info")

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
        active_rules = db.list_rules(enabled_only=True)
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
                buyer=item.buyer.strip() or item.investor_name.strip() or item.procuring_entity_name.strip(),
                price=item.price.strip(),
                location=item.location.strip() or item.prov_name.strip(),
                field_name=item.field_name.strip() or item.invest_field.strip(),
                published_at=_parse_date(item.published_at),
                closing_at=_parse_date(item.closing_at),
                msc_id=item.msc_id.strip(),
                notify_no=item.notify_no.strip(),
                notify_version=item.notify_version.strip(),
                investor_name=item.investor_name.strip(),
                investor_code=item.investor_code.strip(),
                procuring_entity_name=item.procuring_entity_name.strip(),
                plan_no=item.plan_no.strip(),
                plan_type=item.plan_type.strip(),
                plan_url=sanitize_http_url(item.plan_url),
                invest_field=item.invest_field.strip(),
                bid_form=item.bid_form.strip(),
                bid_mode=item.bid_mode.strip(),
                process_apply=item.process_apply.strip(),
                msc_status=item.msc_status.strip(),
                is_internet=item.is_internet.strip(),
                prov_code=item.prov_code.strip(),
                prov_name=item.prov_name.strip(),
                prov_codes=[item.prov_code.strip()] if item.prov_code.strip() else [],
                bid_open_at=_parse_date(item.bid_open_at),
            )

            matched_kws, matched_rids = (
                match_tender_against_rules(raw, active_rules) if active_rules else ([], [])
            )
            if payload.apply_rules and active_rules and not matched_kws:
                skipped += 1
                continue
            if not matched_kws:
                matched_kws = ["(Đồng bộ trình duyệt)"]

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
                    f"Đã nhận {len(payload.items)} tin: lưu {matched} "
                    f"({new_count} tin mới, {matched - new_count} cập nhật/trùng, {skipped} bỏ qua)."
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

    @app.get("/api/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "source": SourceId.MUASAMCONG.value, "stats": db.count_stats()})

    return app
