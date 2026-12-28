"""Compatibility re-export & CLI shim; implementation lives in dauthau_spy.muasamcong.hsmt."""

from __future__ import annotations

import asyncio
import json

from dauthau_spy.db import Database
from dauthau_spy.muasamcong import (
    CATEGORY_LABELS,
    EVAL_FIN_LABELS,
    EVAL_TECH_LABELS,
    FILE_SHARE_PREFIX,
    HSMT_DETAIL_PATH,
    classify_tender,
    crawl_stem_details_into_db,
    fetch_all_tbmt_search_metadata,
    fetch_hsmt_detail,
    format_vnd,
    parse_hsmt_detail,
)

__all__ = [
    "CATEGORY_LABELS",
    "EVAL_FIN_LABELS",
    "EVAL_TECH_LABELS",
    "FILE_SHARE_PREFIX",
    "HSMT_DETAIL_PATH",
    "classify_tender",
    "crawl_stem_details_into_db",
    "fetch_all_tbmt_search_metadata",
    "fetch_hsmt_detail",
    "format_vnd",
    "parse_hsmt_detail",
]


def main() -> None:
    db = Database("data/dauthau_spy.db")
    result = asyncio.run(crawl_stem_details_into_db(db, max_hsmt=90, concurrency=6))
    print("CRAWL_DETAILS_DONE:", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
