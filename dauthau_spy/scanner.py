"""Scan orchestrator running all enabled source connectors independently."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

from dauthau_spy.connectors import default_connectors
from dauthau_spy.connectors.base import BaseConnector
from dauthau_spy.db import Database
from dauthau_spy.matcher import match_tender_against_rules
from dauthau_spy.models import (
    KeywordRule,
    ScanRunSummary,
    SourceId,
    SourceScanResult,
    SourceScanStatus,
)


class ScanAlreadyRunningError(RuntimeError):
    """Raised when a manual scan is triggered while another scan is in progress."""


class ScanService:
    def __init__(
        self,
        db: Database,
        connectors: dict[SourceId, BaseConnector] | None = None,
    ) -> None:
        self.db = db
        self.connectors = connectors or default_connectors()
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._lock.locked()

    async def run_scan(self) -> ScanRunSummary:
        if self._lock.locked():
            raise ScanAlreadyRunningError("Đang có phiên quét chạy, vui lòng đợi hoàn tất.")

        async with self._lock:
            started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            active_rules = self.db.list_rules(enabled_only=True)

            if not active_rules:
                finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                results = [
                    SourceScanResult(
                        source=src,
                        status=SourceScanStatus.SKIPPED,
                        message="Chưa có từ khóa nào đang bật.",
                    )
                    for src in SourceId
                ]
                return self.db.save_scan_run(started_at, finished_at, results)

            tasks = [self._scan_source(src, active_rules) for src in SourceId]
            source_results = await asyncio.gather(*tasks)

            finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return self.db.save_scan_run(started_at, finished_at, list(source_results))

    async def _scan_source(
        self,
        source_id: SourceId,
        active_rules: list[KeywordRule],
    ) -> SourceScanResult:
        rules_for_source = [r for r in active_rules if source_id in r.sources]
        connector = self.connectors.get(source_id)

        if not rules_for_source:
            return SourceScanResult(
                source=source_id,
                status=SourceScanStatus.SKIPPED,
                message="Không có bộ lọc từ khóa nào chọn nguồn này.",
            )
        if connector is None:
            return SourceScanResult(
                source=source_id,
                status=SourceScanStatus.ERROR,
                message="Chưa cấu hình connector cho nguồn này.",
            )

        t0 = time.perf_counter()
        try:
            outcome = await connector.fetch(rules_for_source)
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return SourceScanResult(
                source=source_id,
                status=SourceScanStatus.ERROR,
                message=f"Lỗi không mong đợi: {exc}",
                duration_ms=elapsed_ms,
                quick_search_urls=connector.build_quick_search_urls(rules_for_source),
            )

        matched_count = 0
        new_count = 0
        for raw_tender in outcome.items:
            matched_kws, matched_rids = match_tender_against_rules(raw_tender, rules_for_source)
            if matched_kws:
                is_new, _ = self.db.upsert_tender(raw_tender, matched_kws, matched_rids)
                matched_count += 1
                if is_new:
                    new_count += 1

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return SourceScanResult(
            source=source_id,
            status=outcome.status,
            message=outcome.message,
            fetched_count=len(outcome.items),
            matched_count=matched_count,
            new_count=new_count,
            duration_ms=elapsed_ms,
            quick_search_urls=outcome.quick_search_urls,
        )
