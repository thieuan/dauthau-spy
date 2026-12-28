"""SQLite repository helpers for MSC locations, documents, and E-HSMT requirements."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from dauthau_spy.models import (
    TenderDocument,
    TenderLocation,
    TenderRequirements,
    sanitize_http_url,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_locations(
    conn: sqlite3.Connection,
    tender_id: int,
    locations: list[TenderLocation],
) -> None:
    conn.execute("DELETE FROM tender_locations WHERE tender_id = ?", (tender_id,))
    conn.executemany(
        """
        INSERT INTO tender_locations (tender_id, prov_code, prov_name, district_name)
        VALUES (?, ?, ?, ?)
        """,
        [
            (
                tender_id,
                loc.prov_code.strip(),
                loc.prov_name.strip(),
                loc.district_name.strip(),
            )
            for loc in locations
        ],
    )


def list_locations(conn: sqlite3.Connection, tender_id: int) -> list[TenderLocation]:
    rows = conn.execute(
        "SELECT prov_code, prov_name, district_name FROM tender_locations "
        "WHERE tender_id = ? ORDER BY id ASC",
        (tender_id,),
    ).fetchall()
    return [
        TenderLocation(
            prov_code=r["prov_code"],
            prov_name=r["prov_name"],
            district_name=r["district_name"],
        )
        for r in rows
    ]


def replace_documents(
    conn: sqlite3.Connection,
    tender_id: int,
    docs: list[TenderDocument],
) -> None:
    now = _utc_now_iso()
    conn.execute("DELETE FROM tender_documents WHERE tender_id = ?", (tender_id,))
    conn.executemany(
        """
        INSERT INTO tender_documents
            (tender_id, name, section, url, file_id, bucket_name, file_name, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                tender_id,
                d.name.strip(),
                d.section.strip(),
                sanitize_http_url(d.url),
                d.file_id.strip(),
                d.bucket_name.strip(),
                d.file_name.strip(),
                now,
            )
            for d in docs
        ],
    )


def list_documents(conn: sqlite3.Connection, tender_id: int) -> list[TenderDocument]:
    rows = conn.execute(
        "SELECT id, tender_id, name, section, url, file_id, bucket_name, file_name "
        "FROM tender_documents WHERE tender_id = ? ORDER BY id ASC",
        (tender_id,),
    ).fetchall()
    return [
        TenderDocument(
            id=r["id"],
            tender_id=r["tender_id"],
            name=r["name"],
            section=r["section"],
            url=r["url"],
            file_id=r["file_id"],
            bucket_name=r["bucket_name"],
            file_name=r["file_name"],
        )
        for r in rows
    ]


def list_all_documents_grouped(conn: sqlite3.Connection) -> dict[int, list[TenderDocument]]:
    rows = conn.execute(
        "SELECT id, tender_id, name, section, url, file_id, bucket_name, file_name "
        "FROM tender_documents ORDER BY tender_id ASC, id ASC"
    ).fetchall()
    grouped: dict[int, list[TenderDocument]] = {}
    for r in rows:
        tid = int(r["tender_id"])
        grouped.setdefault(tid, []).append(
            TenderDocument(
                id=r["id"],
                tender_id=tid,
                name=r["name"],
                section=r["section"],
                url=r["url"],
                file_id=r["file_id"],
                bucket_name=r["bucket_name"],
                file_name=r["file_name"],
            )
        )
    return grouped


def upsert_requirements(conn: sqlite3.Connection, req: TenderRequirements) -> None:
    conn.execute(
        """
        INSERT INTO tender_requirements (
            tender_id, category, bid_price, plan_invest_total,
            num_bidder_join, num_bidder_tech, num_clarify_req, num_petition,
            min_revenue_vnd, revenue_years,
            similar_contract_value, similar_contract_year, similar_contract_desc,
            history_contract_year, tax_obligations_req, production_capacity_req,
            personnel_req, personnel_count, effect_time_days, bid_guarantee_info,
            eval_technical, eval_financial, investor_contact,
            requirements_json, hsmt_crawled_at, hsmt_status
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        ON CONFLICT(tender_id) DO UPDATE SET
            category = excluded.category,
            bid_price = CASE
                WHEN excluded.bid_price > 0 THEN excluded.bid_price
                ELSE tender_requirements.bid_price
            END,
            plan_invest_total = CASE
                WHEN excluded.plan_invest_total > 0 THEN excluded.plan_invest_total
                ELSE tender_requirements.plan_invest_total
            END,
            num_bidder_join = excluded.num_bidder_join,
            num_bidder_tech = excluded.num_bidder_tech,
            num_clarify_req = excluded.num_clarify_req,
            num_petition = excluded.num_petition,
            min_revenue_vnd = excluded.min_revenue_vnd,
            revenue_years = excluded.revenue_years,
            similar_contract_value = excluded.similar_contract_value,
            similar_contract_year = excluded.similar_contract_year,
            similar_contract_desc = excluded.similar_contract_desc,
            history_contract_year = excluded.history_contract_year,
            tax_obligations_req = excluded.tax_obligations_req,
            production_capacity_req = excluded.production_capacity_req,
            personnel_req = excluded.personnel_req,
            personnel_count = excluded.personnel_count,
            effect_time_days = excluded.effect_time_days,
            bid_guarantee_info = excluded.bid_guarantee_info,
            eval_technical = excluded.eval_technical,
            eval_financial = excluded.eval_financial,
            investor_contact = excluded.investor_contact,
            requirements_json = excluded.requirements_json,
            hsmt_crawled_at = excluded.hsmt_crawled_at,
            hsmt_status = excluded.hsmt_status
        """,
        (
            req.tender_id,
            req.category,
            float(req.bid_price or 0),
            float(req.plan_invest_total or 0),
            int(req.num_bidder_join or 0),
            int(req.num_bidder_tech or 0),
            int(req.num_clarify_req or 0),
            int(req.num_petition or 0),
            float(req.min_revenue_vnd or 0),
            int(req.revenue_years or 0),
            req.similar_contract_value,
            int(req.similar_contract_year or 0),
            req.similar_contract_desc,
            int(req.history_contract_year or 0),
            1 if req.tax_obligations_req else 0,
            1 if req.production_capacity_req else 0,
            1 if req.personnel_req else 0,
            int(req.personnel_count or 0),
            req.effect_time_days,
            req.bid_guarantee_info,
            req.eval_technical,
            req.eval_financial,
            req.investor_contact,
            req.requirements_json,
            req.hsmt_crawled_at,
            req.hsmt_status,
        ),
    )


def row_to_requirements(row: sqlite3.Row) -> TenderRequirements:
    return TenderRequirements(
        tender_id=int(row["tender_id"]),
        category=row["category"],
        bid_price=float(row["bid_price"] or 0),
        plan_invest_total=float(row["plan_invest_total"] or 0),
        num_bidder_join=int(row["num_bidder_join"] or 0),
        num_bidder_tech=int(row["num_bidder_tech"] or 0),
        num_clarify_req=int(row["num_clarify_req"] or 0),
        num_petition=int(row["num_petition"] or 0),
        min_revenue_vnd=float(row["min_revenue_vnd"] or 0),
        revenue_years=int(row["revenue_years"] or 0),
        similar_contract_value=row["similar_contract_value"],
        similar_contract_year=int(row["similar_contract_year"] or 0),
        similar_contract_desc=row["similar_contract_desc"],
        history_contract_year=int(row["history_contract_year"] or 0),
        tax_obligations_req=bool(row["tax_obligations_req"]),
        production_capacity_req=bool(row["production_capacity_req"]),
        personnel_req=bool(row["personnel_req"]),
        personnel_count=int(row["personnel_count"] or 0),
        effect_time_days=row["effect_time_days"],
        bid_guarantee_info=row["bid_guarantee_info"],
        eval_technical=row["eval_technical"],
        eval_financial=row["eval_financial"],
        investor_contact=row["investor_contact"],
        requirements_json=row["requirements_json"],
        hsmt_crawled_at=row["hsmt_crawled_at"],
        hsmt_status=row["hsmt_status"],
    )


def get_requirements(conn: sqlite3.Connection, tender_id: int) -> TenderRequirements | None:
    row = conn.execute("SELECT * FROM tender_requirements WHERE tender_id = ?", (tender_id,)).fetchone()
    return row_to_requirements(row) if row else None


def list_all_requirements(conn: sqlite3.Connection) -> dict[int, TenderRequirements]:
    rows = conn.execute("SELECT * FROM tender_requirements").fetchall()
    return {int(r["tender_id"]): row_to_requirements(r) for r in rows}
