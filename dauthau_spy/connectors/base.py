"""Base connector interface for bidding data sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from dauthau_spy.models import KeywordRule, RawTender, SourceId, SourceScanStatus

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}


@dataclass(slots=True)
class FetchOutcome:
    status: SourceScanStatus
    message: str
    items: list[RawTender] = field(default_factory=list)
    quick_search_urls: list[dict[str, str]] = field(default_factory=list)


class BaseConnector(ABC):
    source_id: SourceId

    @abstractmethod
    async def fetch(self, rules: list[KeywordRule]) -> FetchOutcome:
        """Fetch raw public tenders for active rules targeting this source."""

    @abstractmethod
    def build_quick_search_urls(self, rules: list[KeywordRule]) -> list[dict[str, str]]:
        """Build browser search links for human-in-the-loop verification."""

    @staticmethod
    def unique_keywords(rules: list[KeywordRule], limit: int = 10) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for rule in rules:
            if not rule.enabled:
                continue
            for kw in rule.include_keywords:
                key = kw.strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    out.append(kw.strip())
                    if len(out) >= limit:
                        return out
        return out
