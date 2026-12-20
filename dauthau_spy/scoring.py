"""Deterministic rule-based Match Score (0-100) and Deadline Radar calculations."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from dauthau_spy.matcher import normalize_vi
from dauthau_spy.models import AppSettings, TenderRecord

_NUM_RE = re.compile(r"(\d[\d\.,\s]*)")


@dataclass(slots=True)
class DeadlineInfo:
    hours_left: float | None
    label: str
    urgency: str  # "critical" | "warning" | "normal" | "expired" | "unknown"


@dataclass(slots=True)
class MatchScore:
    total: int
    tier: str  # "high" | "medium" | "low"
    reasons: list[str] = field(default_factory=list)


def parse_vnd_amount(raw: str) -> int | None:
    """Parse Vietnamese currency strings like '1.500.000.000 VNĐ' or '2,5 tỷ' into VND."""
    if not raw:
        return None
    norm = normalize_vi(raw)
    match = _NUM_RE.search(raw)
    if not match:
        return None
    num_str = match.group(1).strip().replace(" ", "")

    if "ty" in norm:
        # e.g., "2,5 tỷ" or "2.5 tỷ"
        cleaned = num_str.replace(",", ".")
        try:
            return int(float(cleaned) * 1_000_000_000)
        except ValueError:
            return None
    if "trieu" in norm:
        cleaned = num_str.replace(",", ".")
        try:
            return int(float(cleaned) * 1_000_000)
        except ValueError:
            return None

    # Standard VND integer with dot/comma thousand separators: "1.500.000.000" or "1,500,000,000"
    digits_only = re.sub(r"[.,]", "", num_str)
    if digits_only.isdigit():
        val = int(digits_only)
        return val if val > 0 else None
    return None


def compute_deadline_info(closing_at: str, now: datetime | None = None) -> DeadlineInfo:
    """Compute remaining time and urgency tier from stored UTC closing_at ('YYYY-MM-DD HH:MM')."""
    if not closing_at:
        return DeadlineInfo(hours_left=None, label="Chưa rõ hạn", urgency="unknown")
    try:
        dt = datetime.strptime(closing_at.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        return DeadlineInfo(hours_left=None, label=closing_at, urgency="unknown")

    ref = now or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    delta_hours = (dt - ref).total_seconds() / 3600.0

    if delta_hours <= 0:
        return DeadlineInfo(hours_left=delta_hours, label="Đã đóng thầu", urgency="expired")
    if delta_hours <= 24:
        hrs = max(1, int(delta_hours))
        return DeadlineInfo(hours_left=delta_hours, label=f"Còn {hrs} giờ", urgency="critical")
    if delta_hours <= 72:
        days = int(delta_hours // 24)
        rem_hrs = int(delta_hours % 24)
        lbl = f"Còn {days}n {rem_hrs}g" if rem_hrs else f"Còn {days} ngày"
        return DeadlineInfo(hours_left=delta_hours, label=lbl, urgency="warning")

    days = int(delta_hours // 24)
    return DeadlineInfo(hours_left=delta_hours, label=f"Còn {days} ngày", urgency="normal")


def score_tender(
    tender: TenderRecord,
    settings: AppSettings,
    *,
    now: datetime | None = None,
) -> MatchScore:
    """Compute transparent 0-100 score from keywords (40), price (25), province (20), deadline (15)."""
    total = 0
    reasons: list[str] = []

    # 1. Keyword match (max 40)
    real_kws = [
        k for k in tender.matched_keywords if not k.startswith("(")
    ]
    if len(real_kws) >= 2:
        total += 40
        reasons.append(f"+40 từ khóa ({len(real_kws)} khớp)")
    elif len(real_kws) == 1:
        total += 25
        reasons.append(f"+25 từ khóa ({real_kws[0]})")

    # 2. Target price range (max 25)
    amount = parse_vnd_amount(tender.price)
    if amount is not None and (settings.min_price_vnd > 0 or settings.max_price_vnd > 0):
        in_min = settings.min_price_vnd <= 0 or amount >= settings.min_price_vnd
        in_max = settings.max_price_vnd <= 0 or amount <= settings.max_price_vnd
        if in_min and in_max:
            total += 25
            reasons.append("+25 trong tầm giá")
        else:
            reasons.append("+0 ngoài tầm giá")
    elif amount is not None:
        total += 10
        reasons.append("+10 có công bố giá")

    # 3. Preferred province (max 20)
    if settings.preferred_provinces:
        loc_haystack = normalize_vi(f"{tender.location} {tender.buyer} {tender.title}")
        matched_prov = next(
            (p for p in settings.preferred_provinces if normalize_vi(p) and normalize_vi(p) in loc_haystack),
            None,
        )
        if matched_prov:
            total += 20
            reasons.append(f"+20 địa bàn ({matched_prov})")

    # 4. Remaining time before closing (max 15)
    dl = compute_deadline_info(tender.closing_at, now=now)
    if dl.hours_left is not None and dl.hours_left > 0:
        days_left = dl.hours_left / 24.0
        if days_left >= max(1, settings.min_days_left):
            total += 15
            reasons.append(f"+15 đủ thời gian ({dl.label})")
        else:
            total += 5
            reasons.append(f"+5 gấp ({dl.label})")

    tier = "high" if total >= 60 else ("medium" if total >= 30 else "low")
    return MatchScore(total=min(100, total), tier=tier, reasons=reasons)
