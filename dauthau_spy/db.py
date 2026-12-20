"""SQLite persistence layer for keyword rules, scan history, and deduplicated tenders."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from dauthau_spy.models import (
    KeywordRule,
    NoticeType,
    RawTender,
    ScanRunSummary,
    SourceId,
    SourceScanResult,
    SourceScanStatus,
    TenderRecord,
    TenderStatus,
    sanitize_http_url,
)

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS keyword_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    include_keywords TEXT NOT NULL,
    exclude_keywords TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL,
    notice_types TEXT NOT NULL,
    days_back INTEGER NOT NULL DEFAULT 7,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    total_fetched INTEGER NOT NULL DEFAULT 0,
    total_matched INTEGER NOT NULL DEFAULT 0,
    total_new INTEGER NOT NULL DEFAULT 0,
    source_results TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS tenders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    notice_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    buyer TEXT NOT NULL DEFAULT '',
    price TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    closing_at TEXT NOT NULL DEFAULT '',
    matched_keywords TEXT NOT NULL DEFAULT '[]',
    matched_rule_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    notified_at TEXT,
    UNIQUE(source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_tenders_source ON tenders(source);
CREATE INDEX IF NOT EXISTS idx_tenders_status ON tenders(status);
CREATE INDEX IF NOT EXISTS idx_tenders_first_seen ON tenders(first_seen_at DESC);
"""


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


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
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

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

    # --- Tenders (Deduplicated) ---

    def upsert_tender(
        self,
        tender: RawTender,
        matched_keywords: list[str],
        matched_rule_ids: list[int],
    ) -> tuple[bool, int]:
        """Insert or update tender by (source, external_id). Returns (is_new, tender_id)."""
        now = _utc_now_iso()
        safe_url = sanitize_http_url(tender.url)
        pub_str = _fmt_dt(tender.published_at)
        close_str = _fmt_dt(tender.closing_at)

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, matched_keywords, matched_rule_ids FROM tenders "
                "WHERE source = ? AND external_id = ?",
                (tender.source.value, tender.external_id),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO tenders
                        (source, notice_type, external_id, title, url, buyer, price,
                         published_at, closing_at, matched_keywords, matched_rule_ids,
                         status, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tender.source.value,
                        tender.notice_type.value,
                        tender.external_id,
                        tender.title.strip(),
                        safe_url,
                        tender.buyer.strip(),
                        tender.price.strip(),
                        pub_str,
                        close_str,
                        json.dumps(matched_keywords, ensure_ascii=False),
                        json.dumps(matched_rule_ids),
                        TenderStatus.NEW.value,
                        now,
                        now,
                    ),
                )
                assert cur.lastrowid is not None
                return True, cur.lastrowid

            # Merge newly matched keywords/rule_ids without losing previous ones
            old_kws = json.loads(existing["matched_keywords"])
            merged_kws = list(dict.fromkeys([*old_kws, *matched_keywords]))
            old_rids = json.loads(existing["matched_rule_ids"])
            merged_rids = sorted(set([*old_rids, *matched_rule_ids]))

            conn.execute(
                """
                UPDATE tenders
                SET title = COALESCE(NULLIF(?, ''), title),
                    url = COALESCE(NULLIF(?, ''), url),
                    buyer = COALESCE(NULLIF(?, ''), buyer),
                    price = COALESCE(NULLIF(?, ''), price),
                    published_at = COALESCE(NULLIF(?, ''), published_at),
                    closing_at = COALESCE(NULLIF(?, ''), closing_at),
                    matched_keywords = ?,
                    matched_rule_ids = ?,
                    last_seen_at = ?
                WHERE id = ?
                """,
                (
                    tender.title.strip(),
                    safe_url,
                    tender.buyer.strip(),
                    tender.price.strip(),
                    pub_str,
                    close_str,
                    json.dumps(merged_kws, ensure_ascii=False),
                    json.dumps(merged_rids),
                    now,
                    existing["id"],
                ),
            )
            return False, existing["id"]

    def list_tenders(
        self,
        *,
        source: str | None = None,
        notice_type: str | None = None,
        status: str | None = None,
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
        if status:
            clauses.append("status = ?")
            params.append(status)
        if q:
            clauses.append("(title LIKE ? OR external_id LIKE ? OR buyer LIKE ? OR matched_keywords LIKE ?)")
            like = f"%{q.strip()}%"
            params.extend([like, like, like, like])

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
            cur = conn.execute("UPDATE tenders SET status = ? WHERE id = ?", (status.value, tender_id))
            return cur.rowcount > 0

    def mark_all_seen(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tenders SET status = ? WHERE status = ?",
                (TenderStatus.SEEN.value, TenderStatus.NEW.value),
            )
            return cur.rowcount

    def count_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM tenders").fetchone()[0]
            new_cnt = conn.execute("SELECT COUNT(*) FROM tenders WHERE status = 'new'").fetchone()[0]
            rules_active = conn.execute("SELECT COUNT(*) FROM keyword_rules WHERE enabled = 1").fetchone()[0]
            rules_total = conn.execute("SELECT COUNT(*) FROM keyword_rules").fetchone()[0]
        return {
            "tenders_total": total,
            "tenders_new": new_cnt,
            "rules_active": rules_active,
            "rules_total": rules_total,
        }

    @staticmethod
    def _row_to_tender(row: sqlite3.Row) -> TenderRecord:
        return TenderRecord(
            id=row["id"],
            source=SourceId(row["source"]),
            notice_type=NoticeType(row["notice_type"]),
            external_id=row["external_id"],
            title=row["title"],
            url=row["url"],
            buyer=row["buyer"],
            price=row["price"],
            published_at=row["published_at"],
            closing_at=row["closing_at"],
            matched_keywords=json.loads(row["matched_keywords"]),
            matched_rule_ids=json.loads(row["matched_rule_ids"]),
            status=TenderStatus(row["status"]),
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            notified_at=row["notified_at"],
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
