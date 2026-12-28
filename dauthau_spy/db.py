"""SQLite persistence layer with idempotent MSC migrations."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from dauthau_spy import db_msc
from dauthau_spy.db_schema import init_schema
from dauthau_spy.models import (
    DEFAULT_CHECKLIST_ITEMS,
    AppSettings,
    ChecklistItem,
    KeywordRule,
    NoticeType,
    RawTender,
    ScanRunSummary,
    SourceId,
    SourceScanResult,
    SourceScanStatus,
    TenderDocument,
    TenderLocation,
    TenderRecord,
    TenderRequirements,
    TenderStatus,
    parse_tender_status,
    sanitize_http_url,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def _default_checklist_json() -> str:
    return json.dumps(
        [{"label": item, "done": False} for item in DEFAULT_CHECKLIST_ITEMS],
        ensure_ascii=False,
    )


class Database:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            init_schema(conn)

    # --- App Settings (Radar Scoring & Telegram) ---

    def get_settings(self) -> AppSettings:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        kv = {r["key"]: r["value"] for r in rows}
        provinces: list[str] = []
        if "preferred_provinces" in kv:
            try:
                provinces = json.loads(kv["preferred_provinces"])
            except json.JSONDecodeError:
                provinces = []
        return AppSettings(
            min_price_vnd=int(kv.get("min_price_vnd", "0") or 0),
            max_price_vnd=int(kv.get("max_price_vnd", "0") or 0),
            preferred_provinces=provinces,
            min_days_left=int(kv.get("min_days_left", "5") or 5),
            telegram_bot_token=kv.get("telegram_bot_token", ""),
            telegram_chat_id=kv.get("telegram_chat_id", ""),
            telegram_enabled=kv.get("telegram_enabled", "0") == "1",
        )

    def save_settings(self, settings: AppSettings) -> AppSettings:
        pairs = {
            "min_price_vnd": str(max(0, int(settings.min_price_vnd))),
            "max_price_vnd": str(max(0, int(settings.max_price_vnd))),
            "preferred_provinces": json.dumps(settings.preferred_provinces, ensure_ascii=False),
            "min_days_left": str(max(0, min(90, int(settings.min_days_left)))),
            "telegram_bot_token": settings.telegram_bot_token.strip(),
            "telegram_chat_id": settings.telegram_chat_id.strip(),
            "telegram_enabled": "1" if settings.telegram_enabled else "0",
        }
        with self._connect() as conn:
            for k, v in pairs.items():
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
        return self.get_settings()

    # --- Keyword Rules ---

    def list_rules(self, *, enabled_only: bool = False) -> list[KeywordRule]:
        query = "SELECT * FROM keyword_rules"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY id DESC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [self._row_to_rule(r) for r in rows]

    def get_rule(self, rule_id: int) -> KeywordRule | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM keyword_rules WHERE id = ?", (rule_id,)).fetchone()
        return self._row_to_rule(row) if row else None

    def create_rule(self, rule: KeywordRule) -> KeywordRule:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO keyword_rules
                    (name, include_keywords, exclude_keywords, sources, notice_types,
                     days_back, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule.name.strip(),
                    json.dumps(rule.include_keywords, ensure_ascii=False),
                    json.dumps(rule.exclude_keywords, ensure_ascii=False),
                    json.dumps([s.value for s in rule.sources]),
                    json.dumps([t.value for t in rule.notice_types]),
                    max(0, int(rule.days_back)),
                    1 if rule.enabled else 0,
                    now,
                    now,
                ),
            )
            rule_id = cur.lastrowid
        assert rule_id is not None
        created = self.get_rule(rule_id)
        assert created is not None
        return created

    def update_rule(self, rule_id: int, rule: KeywordRule) -> KeywordRule | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE keyword_rules
                SET name = ?, include_keywords = ?, exclude_keywords = ?,
                    sources = ?, notice_types = ?, days_back = ?,
                    enabled = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    rule.name.strip(),
                    json.dumps(rule.include_keywords, ensure_ascii=False),
                    json.dumps(rule.exclude_keywords, ensure_ascii=False),
                    json.dumps([s.value for s in rule.sources]),
                    json.dumps([t.value for t in rule.notice_types]),
                    max(0, int(rule.days_back)),
                    1 if rule.enabled else 0,
                    now,
                    rule_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return self.get_rule(rule_id)

    def toggle_rule(self, rule_id: int) -> KeywordRule | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE keyword_rules SET enabled = CASE WHEN enabled = 1 THEN 0 ELSE 1 END, "
                "updated_at = ? WHERE id = ?",
                (now, rule_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_rule(rule_id)

    def delete_rule(self, rule_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM keyword_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_rule(row: sqlite3.Row) -> KeywordRule:
        valid_sources = {s.value for s in SourceId}
        valid_types = {t.value for t in NoticeType}
        parsed_sources = [SourceId(s) for s in json.loads(row["sources"]) if s in valid_sources]
        parsed_types = [NoticeType(t) for t in json.loads(row["notice_types"]) if t in valid_types]
        return KeywordRule(
            id=row["id"],
            name=row["name"],
            include_keywords=json.loads(row["include_keywords"]),
            exclude_keywords=json.loads(row["exclude_keywords"]),
            sources=parsed_sources or [SourceId.MUASAMCONG],
            notice_types=parsed_types or list(NoticeType),
            days_back=row["days_back"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # --- Tenders (Deduplicated + Pipeline) ---

    def upsert_tender(
        self,
        tender: RawTender,
        matched_keywords: list[str],
        matched_rule_ids: list[int],
    ) -> tuple[bool, int]:
        """Insert or update tender by (source, external_id). Returns (is_new, tender_id)."""
        now = _utc_now_iso()
        safe_url = sanitize_http_url(tender.url)
        safe_plan_url = sanitize_http_url(tender.plan_url)
        pub_str = _fmt_dt(tender.published_at)
        close_str = _fmt_dt(tender.closing_at)
        open_str = _fmt_dt(tender.bid_open_at)
        crawled_str = tender.crawled_at.strip() or now
        prov_codes_in = list(dict.fromkeys(c for c in tender.prov_codes if c))

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, matched_keywords, matched_rule_ids, prov_codes FROM tenders "
                "WHERE source = ? AND external_id = ?",
                (tender.source.value, tender.external_id),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO tenders
                        (source, notice_type, external_id, title, url, buyer, price,
                         location, field_name, published_at, closing_at,
                         matched_keywords, matched_rule_ids, status, checklist,
                         first_seen_at, last_seen_at,
                         msc_id, notify_no, notify_version, notify_no_stand,
                         investor_name, investor_code, procuring_entity_name,
                         plan_no, plan_type, plan_url, invest_field,
                         bid_form, bid_mode, process_apply, msc_status, is_internet,
                         prov_code, prov_name, prov_codes,
                         bid_open_at, crawled_at, raw_json)
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        tender.source.value,
                        tender.notice_type.value,
                        tender.external_id,
                        tender.title.strip(),
                        safe_url,
                        tender.buyer.strip(),
                        tender.price.strip(),
                        tender.location.strip(),
                        tender.field_name.strip(),
                        pub_str,
                        close_str,
                        json.dumps(matched_keywords, ensure_ascii=False),
                        json.dumps(matched_rule_ids),
                        TenderStatus.NEW.value,
                        _default_checklist_json(),
                        now,
                        now,
                        tender.msc_id.strip(),
                        tender.notify_no.strip(),
                        tender.notify_version.strip(),
                        tender.notify_no_stand.strip(),
                        tender.investor_name.strip(),
                        tender.investor_code.strip(),
                        tender.procuring_entity_name.strip(),
                        tender.plan_no.strip(),
                        tender.plan_type.strip(),
                        safe_plan_url,
                        tender.invest_field.strip(),
                        tender.bid_form.strip(),
                        tender.bid_mode.strip(),
                        tender.process_apply.strip(),
                        tender.msc_status.strip(),
                        str(tender.is_internet).strip(),
                        tender.prov_code.strip(),
                        tender.prov_name.strip(),
                        json.dumps(prov_codes_in, ensure_ascii=False),
                        open_str,
                        crawled_str,
                        tender.raw_json,
                    ),
                )
                assert cur.lastrowid is not None
                tender_id = cur.lastrowid
                if tender.locations:
                    db_msc.write_locations(conn, tender_id, tender.locations)
                return True, tender_id

            old_kws = json.loads(existing["matched_keywords"])
            merged_kws = list(dict.fromkeys([*old_kws, *matched_keywords]))
            old_rids = json.loads(existing["matched_rule_ids"])
            merged_rids = sorted(set([*old_rids, *matched_rule_ids]))
            old_provs = json.loads(existing["prov_codes"] or "[]")
            merged_provs = list(dict.fromkeys([*old_provs, *prov_codes_in]))

            conn.execute(
                """
                UPDATE tenders
                SET title = COALESCE(NULLIF(?, ''), title),
                    url = COALESCE(NULLIF(?, ''), url),
                    buyer = COALESCE(NULLIF(?, ''), buyer),
                    price = COALESCE(NULLIF(?, ''), price),
                    location = COALESCE(NULLIF(?, ''), location),
                    field_name = COALESCE(NULLIF(?, ''), field_name),
                    published_at = COALESCE(NULLIF(?, ''), published_at),
                    closing_at = COALESCE(NULLIF(?, ''), closing_at),
                    matched_keywords = ?,
                    matched_rule_ids = ?,
                    last_seen_at = ?,
                    msc_id = COALESCE(NULLIF(?, ''), msc_id),
                    notify_no = COALESCE(NULLIF(?, ''), notify_no),
                    notify_version = COALESCE(NULLIF(?, ''), notify_version),
                    notify_no_stand = COALESCE(NULLIF(?, ''), notify_no_stand),
                    investor_name = COALESCE(NULLIF(?, ''), investor_name),
                    investor_code = COALESCE(NULLIF(?, ''), investor_code),
                    procuring_entity_name = COALESCE(NULLIF(?, ''), procuring_entity_name),
                    plan_no = COALESCE(NULLIF(?, ''), plan_no),
                    plan_type = COALESCE(NULLIF(?, ''), plan_type),
                    plan_url = COALESCE(NULLIF(?, ''), plan_url),
                    invest_field = COALESCE(NULLIF(?, ''), invest_field),
                    bid_form = COALESCE(NULLIF(?, ''), bid_form),
                    bid_mode = COALESCE(NULLIF(?, ''), bid_mode),
                    process_apply = COALESCE(NULLIF(?, ''), process_apply),
                    msc_status = COALESCE(NULLIF(?, ''), msc_status),
                    is_internet = COALESCE(NULLIF(?, ''), is_internet),
                    prov_code = COALESCE(NULLIF(?, ''), prov_code),
                    prov_name = COALESCE(NULLIF(?, ''), prov_name),
                    prov_codes = ?,
                    bid_open_at = COALESCE(NULLIF(?, ''), bid_open_at),
                    crawled_at = COALESCE(NULLIF(?, ''), crawled_at),
                    raw_json = COALESCE(NULLIF(?, ''), raw_json)
                WHERE id = ?
                """,
                (
                    tender.title.strip(),
                    safe_url,
                    tender.buyer.strip(),
                    tender.price.strip(),
                    tender.location.strip(),
                    tender.field_name.strip(),
                    pub_str,
                    close_str,
                    json.dumps(merged_kws, ensure_ascii=False),
                    json.dumps(merged_rids),
                    now,
                    tender.msc_id.strip(),
                    tender.notify_no.strip(),
                    tender.notify_version.strip(),
                    tender.notify_no_stand.strip(),
                    tender.investor_name.strip(),
                    tender.investor_code.strip(),
                    tender.procuring_entity_name.strip(),
                    tender.plan_no.strip(),
                    tender.plan_type.strip(),
                    safe_plan_url,
                    tender.invest_field.strip(),
                    tender.bid_form.strip(),
                    tender.bid_mode.strip(),
                    tender.process_apply.strip(),
                    tender.msc_status.strip(),
                    str(tender.is_internet).strip(),
                    tender.prov_code.strip(),
                    tender.prov_name.strip(),
                    json.dumps(merged_provs, ensure_ascii=False),
                    open_str,
                    crawled_str,
                    tender.raw_json,
                    existing["id"],
                ),
            )
            if tender.locations:
                db_msc.write_locations(conn, existing["id"], tender.locations)
            return False, existing["id"]

    # --- MSC Extended Repositories (delegated to db_msc) ---

    def replace_tender_locations(self, tender_id: int, locations: list[TenderLocation]) -> None:
        with self._connect() as conn:
            db_msc.write_locations(conn, tender_id, locations)

    def list_tender_locations(self, tender_id: int) -> list[TenderLocation]:
        with self._connect() as conn:
            return db_msc.list_locations(conn, tender_id)

    def replace_tender_documents(self, tender_id: int, docs: list[TenderDocument]) -> None:
        with self._connect() as conn:
            db_msc.replace_documents(conn, tender_id, docs)

    def list_tender_documents(self, tender_id: int) -> list[TenderDocument]:
        with self._connect() as conn:
            return db_msc.list_documents(conn, tender_id)

    def list_all_documents_grouped(self) -> dict[int, list[TenderDocument]]:
        with self._connect() as conn:
            return db_msc.list_all_documents_grouped(conn)

    def upsert_tender_requirements(self, req: TenderRequirements) -> None:
        with self._connect() as conn:
            db_msc.upsert_requirements(conn, req)

    def get_tender_requirements(self, tender_id: int) -> TenderRequirements | None:
        with self._connect() as conn:
            return db_msc.get_requirements(conn, tender_id)

    def list_all_requirements(self) -> dict[int, TenderRequirements]:
        with self._connect() as conn:
            return db_msc.list_all_requirements(conn)

    def update_tender_price(self, tender_id: int, price: str) -> None:
        if not price:
            return
        with self._connect() as conn:
            conn.execute("UPDATE tenders SET price = ? WHERE id = ?", (price.strip(), tender_id))

    def get_tender(self, tender_id: int) -> TenderRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tenders WHERE id = ?", (tender_id,)).fetchone()
        return self._row_to_tender(row) if row else None

    def list_tenders(
        self,
        *,
        source: str | None = None,
        notice_type: str | None = None,
        status: str | None = None,
        invest_field: str | None = None,
        prov_code: str | None = None,
        q: str | None = None,
        limit: int = 200,
    ) -> list[TenderRecord]:
        clauses: list[str] = []
        params: list[object] = []

        if source:
            clauses.append("source = ?")
            params.append(source)
        if notice_type:
            clauses.append("notice_type = ?")
            params.append(notice_type)
        if invest_field:
            clauses.append("invest_field = ?")
            params.append(invest_field)
        if prov_code:
            clauses.append(
                "(prov_code = ? OR EXISTS ("
                "SELECT 1 FROM tender_locations tl WHERE tl.tender_id = tenders.id AND tl.prov_code = ?"
                "))"
            )
            params.extend([prov_code, prov_code])
        if status:
            if status == TenderStatus.EVALUATING.value:
                clauses.append("status IN ('evaluating', 'seen')")
            else:
                clauses.append("status = ?")
                params.append(status)
        if q:
            clauses.append(
                "(title LIKE ? OR external_id LIKE ? OR buyer LIKE ? "
                "OR investor_name LIKE ? OR procuring_entity_name LIKE ? "
                "OR plan_no LIKE ? OR location LIKE ? OR matched_keywords LIKE ?)"
            )
            like = f"%{q.strip()}%"
            params.extend([like, like, like, like, like, like, like, like])

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM tenders{where} "
            "ORDER BY CASE WHEN status = 'new' THEN 0 ELSE 1 END, "
            "first_seen_at DESC, id DESC LIMIT ?"
        )
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        valid_sources = {s.value for s in SourceId}
        valid_types = {t.value for t in NoticeType}
        return [
            self._row_to_tender(r)
            for r in rows
            if r["source"] in valid_sources and r["notice_type"] in valid_types
        ]

    def set_tender_status(self, tender_id: int, status: TenderStatus) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tenders SET status = ? WHERE id = ?",
                (status.value, tender_id),
            )
            return cur.rowcount > 0

    def update_tender_workspace(
        self,
        tender_id: int,
        *,
        status: TenderStatus,
        notes: str,
        checklist: list[ChecklistItem],
    ) -> bool:
        serialized = json.dumps(
            [{"label": c.label, "done": c.done} for c in checklist],
            ensure_ascii=False,
        )
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tenders SET status = ?, notes = ?, checklist = ? WHERE id = ?",
                (status.value, notes.strip(), serialized, tender_id),
            )
            return cur.rowcount > 0

    def record_alert_milestone(self, tender_id: int, milestone: str) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT alerted_milestones FROM tenders WHERE id = ?",
                (tender_id,),
            ).fetchone()
            if not row:
                return
            existing = json.loads(row["alerted_milestones"] or "[]")
            if milestone not in existing:
                existing.append(milestone)
            conn.execute(
                "UPDATE tenders SET alerted_milestones = ?, notified_at = ? WHERE id = ?",
                (json.dumps(existing), now, tender_id),
            )

    def mark_all_seen(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tenders SET status = ? WHERE status = ? AND source = ?",
                (TenderStatus.EVALUATING.value, TenderStatus.NEW.value, SourceId.MUASAMCONG.value),
            )
            return cur.rowcount

    def count_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM tenders WHERE source = ?",
                (SourceId.MUASAMCONG.value,),
            ).fetchone()[0]
            new_cnt = conn.execute(
                "SELECT COUNT(*) FROM tenders WHERE source = ? AND status = 'new'",
                (SourceId.MUASAMCONG.value,),
            ).fetchone()[0]
            preparing_cnt = conn.execute(
                "SELECT COUNT(*) FROM tenders WHERE source = ? AND status = 'preparing'",
                (SourceId.MUASAMCONG.value,),
            ).fetchone()[0]
            rules_active = conn.execute(
                "SELECT COUNT(*) FROM keyword_rules WHERE enabled = 1"
            ).fetchone()[0]
            rules_total = conn.execute("SELECT COUNT(*) FROM keyword_rules").fetchone()[0]
        return {
            "tenders_total": total,
            "tenders_new": new_cnt,
            "tenders_preparing": preparing_cnt,
            "rules_active": rules_active,
            "rules_total": rules_total,
        }

    @staticmethod
    def _row_to_tender(row: sqlite3.Row) -> TenderRecord:
        raw_cl = json.loads(row["checklist"] or "[]")
        if not raw_cl:
            checklist = [ChecklistItem(label=lbl, done=False) for lbl in DEFAULT_CHECKLIST_ITEMS]
        else:
            checklist = [
                ChecklistItem(label=str(c.get("label", "")), done=bool(c.get("done", False)))
                for c in raw_cl
                if c.get("label")
            ]
        return TenderRecord(
            id=row["id"],
            source=SourceId(row["source"]),
            notice_type=NoticeType(row["notice_type"]),
            external_id=row["external_id"],
            title=row["title"],
            url=row["url"],
            buyer=row["buyer"],
            price=row["price"],
            location=row["location"],
            field_name=row["field_name"],
            published_at=row["published_at"],
            closing_at=row["closing_at"],
            matched_keywords=json.loads(row["matched_keywords"]),
            matched_rule_ids=json.loads(row["matched_rule_ids"]),
            status=parse_tender_status(row["status"]),
            notes=row["notes"],
            checklist=checklist,
            alerted_milestones=json.loads(row["alerted_milestones"] or "[]"),
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            notified_at=row["notified_at"],
            msc_id=row["msc_id"],
            notify_no=row["notify_no"],
            notify_version=row["notify_version"],
            notify_no_stand=row["notify_no_stand"],
            investor_name=row["investor_name"],
            investor_code=row["investor_code"],
            procuring_entity_name=row["procuring_entity_name"],
            plan_no=row["plan_no"],
            plan_type=row["plan_type"],
            plan_url=row["plan_url"],
            invest_field=row["invest_field"],
            bid_form=row["bid_form"],
            bid_mode=row["bid_mode"],
            process_apply=row["process_apply"],
            msc_status=row["msc_status"],
            is_internet=row["is_internet"],
            prov_code=row["prov_code"],
            prov_name=row["prov_name"],
            prov_codes=json.loads(row["prov_codes"] or "[]"),
            bid_open_at=row["bid_open_at"],
            crawled_at=row["crawled_at"],
            raw_json=row["raw_json"],
        )

    # --- Scan Runs ---

    def save_scan_run(
        self,
        started_at: str,
        finished_at: str,
        sources: list[SourceScanResult],
    ) -> ScanRunSummary:
        total_fetched = sum(s.fetched_count for s in sources)
        total_matched = sum(s.matched_count for s in sources)
        total_new = sum(s.new_count for s in sources)
        serialized = [
            {
                "source": s.source.value,
                "status": s.status.value,
                "message": s.message,
                "fetched_count": s.fetched_count,
                "matched_count": s.matched_count,
                "new_count": s.new_count,
                "duration_ms": s.duration_ms,
                "quick_search_urls": s.quick_search_urls,
            }
            for s in sources
        ]
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scan_runs
                    (started_at, finished_at, total_fetched, total_matched, total_new, source_results)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    finished_at,
                    total_fetched,
                    total_matched,
                    total_new,
                    json.dumps(serialized, ensure_ascii=False),
                ),
            )
            run_id = cur.lastrowid
        assert run_id is not None
        return ScanRunSummary(
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            total_fetched=total_fetched,
            total_matched=total_matched,
            total_new=total_new,
            sources=sources,
        )

    def list_scan_runs(self, limit: int = 20) -> list[ScanRunSummary]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        runs: list[ScanRunSummary] = []
        valid_sources = {s.value for s in SourceId}
        for row in rows:
            raw_sources = json.loads(row["source_results"])
            src_list = [
                SourceScanResult(
                    source=SourceId(item["source"]),
                    status=SourceScanStatus(item["status"]),
                    message=item["message"],
                    fetched_count=item.get("fetched_count", 0),
                    matched_count=item.get("matched_count", 0),
                    new_count=item.get("new_count", 0),
                    duration_ms=item.get("duration_ms", 0),
                    quick_search_urls=item.get("quick_search_urls", []),
                )
                for item in raw_sources
                if item.get("source") in valid_sources
            ]
            runs.append(
                ScanRunSummary(
                    run_id=row["id"],
                    started_at=row["started_at"],
                    finished_at=row["finished_at"],
                    total_fetched=row["total_fetched"],
                    total_matched=row["total_matched"],
                    total_new=row["total_new"],
                    sources=src_list,
                )
            )
        return runs
