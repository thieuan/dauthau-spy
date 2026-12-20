"""Vietnamese accent-insensitive keyword matching engine."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime, timedelta

from dauthau_spy.models import KeywordRule, RawTender

_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


def normalize_vi(text: str) -> str:
    """Lowercase, strip Vietnamese diacritics (including đ/Đ), ignore punctuation, collapse whitespace."""
    if not text:
        return ""
    replaced = text.replace("đ", "d").replace("Đ", "d")
    decomposed = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    no_punct = _PUNCT_RE.sub(" ", stripped.lower())
    return _WS_RE.sub(" ", no_punct).strip()


def parse_keyword_list(raw: str) -> list[str]:
    """Split comma/newline/semicolon-separated keywords into clean deduplicated list."""
    if not raw:
        return []
    parts = re.split(r"[,;\r\n]+", raw)
    seen: set[str] = set()
    result: list[str] = []
    for part in parts:
        cleaned = _WS_RE.sub(" ", part).strip()
        key = normalize_vi(cleaned)
        if cleaned and key and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def match_rule(
    tender: RawTender,
    rule: KeywordRule,
    *,
    now: datetime | None = None,
) -> list[str]:
    """Return list of matched include keywords if tender satisfies rule, else empty list."""
    if not rule.enabled:
        return []
    if tender.source not in rule.sources:
        return []
    if tender.notice_type not in rule.notice_types:
        return []

    if rule.days_back > 0 and tender.published_at is not None:
        ref_now = now or datetime.now(UTC)
        pub = tender.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=UTC)
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=UTC)
        cutoff = ref_now - timedelta(days=rule.days_back)
        if pub < cutoff:
            return []

    haystack = normalize_vi(f"{tender.title} {tender.summary} {tender.buyer} {tender.external_id}")
    if not haystack:
        return []

    # Exclude takes precedence
    for ex in rule.exclude_keywords:
        ex_norm = normalize_vi(ex)
        if ex_norm and ex_norm in haystack:
            return []

    matched: list[str] = []
    for kw in rule.include_keywords:
        kw_norm = normalize_vi(kw)
        if kw_norm and kw_norm in haystack:
            matched.append(kw)
    return matched


def match_tender_against_rules(
    tender: RawTender,
    rules: list[KeywordRule],
    *,
    now: datetime | None = None,
) -> tuple[list[str], list[int]]:
    """Match a tender against all active rules, returning (matched_keywords, matched_rule_ids)."""
    matched_keywords: list[str] = []
    seen_kw: set[str] = set()
    matched_rule_ids: list[int] = []

    for rule in rules:
        hits = match_rule(tender, rule, now=now)
        if hits:
            if rule.id is not None:
                matched_rule_ids.append(rule.id)
            for kw in hits:
                norm = normalize_vi(kw)
                if norm not in seen_kw:
                    seen_kw.add(norm)
                    matched_keywords.append(kw)

    return matched_keywords, matched_rule_ids
