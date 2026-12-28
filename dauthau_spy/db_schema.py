"""SQLite schema DDL and idempotent migrations for dauthau-spy."""

from __future__ import annotations

import sqlite3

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
    location TEXT NOT NULL DEFAULT '',
    field_name TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    closing_at TEXT NOT NULL DEFAULT '',
    matched_keywords TEXT NOT NULL DEFAULT '[]',
    matched_rule_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT NOT NULL DEFAULT '',
    checklist TEXT NOT NULL DEFAULT '[]',
    alerted_milestones TEXT NOT NULL DEFAULT '[]',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    notified_at TEXT,
    msc_id TEXT NOT NULL DEFAULT '',
    notify_no TEXT NOT NULL DEFAULT '',
    notify_version TEXT NOT NULL DEFAULT '',
    notify_no_stand TEXT NOT NULL DEFAULT '',
    investor_name TEXT NOT NULL DEFAULT '',
    investor_code TEXT NOT NULL DEFAULT '',
    procuring_entity_name TEXT NOT NULL DEFAULT '',
    plan_no TEXT NOT NULL DEFAULT '',
    plan_type TEXT NOT NULL DEFAULT '',
    plan_url TEXT NOT NULL DEFAULT '',
    invest_field TEXT NOT NULL DEFAULT '',
    bid_form TEXT NOT NULL DEFAULT '',
    bid_mode TEXT NOT NULL DEFAULT '',
    process_apply TEXT NOT NULL DEFAULT '',
    msc_status TEXT NOT NULL DEFAULT '',
    is_internet TEXT NOT NULL DEFAULT '',
    prov_code TEXT NOT NULL DEFAULT '',
    prov_name TEXT NOT NULL DEFAULT '',
    prov_codes TEXT NOT NULL DEFAULT '[]',
    bid_open_at TEXT NOT NULL DEFAULT '',
    crawled_at TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '',
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS tender_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id INTEGER NOT NULL,
    prov_code TEXT NOT NULL DEFAULT '',
    prov_name TEXT NOT NULL DEFAULT '',
    district_name TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(tender_id) REFERENCES tenders(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tender_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    file_id TEXT NOT NULL DEFAULT '',
    bucket_name TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(tender_id) REFERENCES tenders(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tender_requirements (
    tender_id INTEGER PRIMARY KEY,
    category TEXT NOT NULL DEFAULT '',
    bid_price REAL NOT NULL DEFAULT 0,
    plan_invest_total REAL NOT NULL DEFAULT 0,
    num_bidder_join INTEGER NOT NULL DEFAULT 0,
    num_bidder_tech INTEGER NOT NULL DEFAULT 0,
    num_clarify_req INTEGER NOT NULL DEFAULT 0,
    num_petition INTEGER NOT NULL DEFAULT 0,
    min_revenue_vnd REAL NOT NULL DEFAULT 0,
    revenue_years INTEGER NOT NULL DEFAULT 0,
    similar_contract_value TEXT NOT NULL DEFAULT '',
    similar_contract_year INTEGER NOT NULL DEFAULT 0,
    similar_contract_desc TEXT NOT NULL DEFAULT '',
    history_contract_year INTEGER NOT NULL DEFAULT 0,
    tax_obligations_req INTEGER NOT NULL DEFAULT 0,
    production_capacity_req INTEGER NOT NULL DEFAULT 0,
    personnel_req INTEGER NOT NULL DEFAULT 0,
    personnel_count INTEGER NOT NULL DEFAULT 0,
    effect_time_days TEXT NOT NULL DEFAULT '',
    bid_guarantee_info TEXT NOT NULL DEFAULT '',
    eval_technical TEXT NOT NULL DEFAULT '',
    eval_financial TEXT NOT NULL DEFAULT '',
    investor_contact TEXT NOT NULL DEFAULT '',
    requirements_json TEXT NOT NULL DEFAULT '',
    hsmt_crawled_at TEXT NOT NULL DEFAULT '',
    hsmt_status TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(tender_id) REFERENCES tenders(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_tenders_source ON tenders(source);
CREATE INDEX IF NOT EXISTS idx_tenders_status ON tenders(status);
CREATE INDEX IF NOT EXISTS idx_tenders_notice_type ON tenders(notice_type);
CREATE INDEX IF NOT EXISTS idx_tenders_first_seen ON tenders(first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_tenders_closing_at ON tenders(closing_at);
CREATE INDEX IF NOT EXISTS idx_tenders_invest_field ON tenders(invest_field);
CREATE INDEX IF NOT EXISTS idx_tenders_prov_code ON tenders(prov_code);
CREATE INDEX IF NOT EXISTS idx_tenders_plan_no ON tenders(plan_no);
CREATE INDEX IF NOT EXISTS idx_tender_locations_tender_id ON tender_locations(tender_id);
CREATE INDEX IF NOT EXISTS idx_tender_locations_prov_code ON tender_locations(prov_code);
CREATE INDEX IF NOT EXISTS idx_tender_documents_tender_id ON tender_documents(tender_id);
CREATE INDEX IF NOT EXISTS idx_tender_requirements_category ON tender_requirements(category);
CREATE INDEX IF NOT EXISTS idx_tender_requirements_status ON tender_requirements(hsmt_status);
"""

TENDER_MIGRATION_COLUMNS: list[tuple[str, str]] = [
    ("location", "TEXT NOT NULL DEFAULT ''"),
    ("field_name", "TEXT NOT NULL DEFAULT ''"),
    ("notes", "TEXT NOT NULL DEFAULT ''"),
    ("checklist", "TEXT NOT NULL DEFAULT '[]'"),
    ("alerted_milestones", "TEXT NOT NULL DEFAULT '[]'"),
    ("msc_id", "TEXT NOT NULL DEFAULT ''"),
    ("notify_no", "TEXT NOT NULL DEFAULT ''"),
    ("notify_version", "TEXT NOT NULL DEFAULT ''"),
    ("notify_no_stand", "TEXT NOT NULL DEFAULT ''"),
    ("investor_name", "TEXT NOT NULL DEFAULT ''"),
    ("investor_code", "TEXT NOT NULL DEFAULT ''"),
    ("procuring_entity_name", "TEXT NOT NULL DEFAULT ''"),
    ("plan_no", "TEXT NOT NULL DEFAULT ''"),
    ("plan_type", "TEXT NOT NULL DEFAULT ''"),
    ("plan_url", "TEXT NOT NULL DEFAULT ''"),
    ("invest_field", "TEXT NOT NULL DEFAULT ''"),
    ("bid_form", "TEXT NOT NULL DEFAULT ''"),
    ("bid_mode", "TEXT NOT NULL DEFAULT ''"),
    ("process_apply", "TEXT NOT NULL DEFAULT ''"),
    ("msc_status", "TEXT NOT NULL DEFAULT ''"),
    ("is_internet", "TEXT NOT NULL DEFAULT ''"),
    ("prov_code", "TEXT NOT NULL DEFAULT ''"),
    ("prov_name", "TEXT NOT NULL DEFAULT ''"),
    ("prov_codes", "TEXT NOT NULL DEFAULT '[]'"),
    ("bid_open_at", "TEXT NOT NULL DEFAULT ''"),
    ("crawled_at", "TEXT NOT NULL DEFAULT ''"),
    ("raw_json", "TEXT NOT NULL DEFAULT ''"),
]


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables, apply idempotent column migrations, and ensure indexes exist."""
    conn.executescript(SCHEMA_SQL)
    existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(tenders)").fetchall()}
    for col_name, col_def in TENDER_MIGRATION_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE tenders ADD COLUMN {col_name} {col_def}")
    conn.executescript(INDEX_SQL)
