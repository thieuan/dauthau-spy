"""Telegram Bot deadline alerting for tracked bidding opportunities."""

from __future__ import annotations

import logging

import httpx

from dauthau_spy.db import Database
from dauthau_spy.models import ACTIVE_RADAR_STAGES, STAGE_LABELS, TenderRecord
from dauthau_spy.scoring import compute_deadline_info

# Prevent httpx INFO logs from ever printing Telegram bot token URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)


async def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Send a plain text message via Telegram Bot API without leaking token in errors."""
    token = bot_token.strip()
    cid = chat_id.strip()
    if not token or not cid:
        return False, "Chưa nhập đủ Telegram Bot Token hoặc Chat ID."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                url,
                json={"chat_id": cid, "text": text, "disable_web_page_preview": True},
            )
            if resp.status_code == 200:
                return True, "Đã gửi thông báo Telegram thành công."
            return False, f"Telegram API trả lỗi HTTP {resp.status_code}."
    except Exception:
        return False, "Không thể kết nối tới Telegram API (kiểm tra mạng hoặc Bot Token)."


def _format_alert_text(tender: TenderRecord, milestone: str, label: str) -> str:
    prefix = "🚨 GẤP (≤ 24h)" if milestone == "24h" else "⚠️ SẮP HẾT HẠN (≤ 3 ngày)"
    stage_lbl = STAGE_LABELS.get(tender.status, tender.status.value)
    lines = [
        f"{prefix} — {label}",
        f"Mã: {tender.external_id} ({tender.notice_type.value})",
        f"Gói thầu: {tender.title}",
        f"Giai đoạn: {stage_lbl}",
    ]
    if tender.buyer:
        lines.append(f"Bên mời thầu: {tender.buyer}")
    if tender.price:
        lines.append(f"Giá: {tender.price}")
    if tender.closing_at:
        lines.append(f"Hạn đóng thầu (UTC): {tender.closing_at}")
    if tender.url:
        lines.append(f"Link: {tender.url}")
    return "\n".join(lines)


async def check_and_send_deadline_alerts(db: Database) -> tuple[int, str]:
    """Check active pipeline tenders for 72h / 24h closing milestones and notify via Telegram."""
    settings = db.get_settings()
    if not settings.telegram_enabled or not settings.telegram_bot_token or not settings.telegram_chat_id:
        return 0, "Cảnh báo Telegram đang tắt hoặc chưa cấu hình."

    tenders = db.list_tenders(limit=500)
    sent = 0
    errors = 0

    for tender in tenders:
        if tender.status not in ACTIVE_RADAR_STAGES:
            continue
        dl = compute_deadline_info(tender.closing_at)
        if dl.urgency not in {"critical", "warning"}:
            continue

        milestone = "24h" if dl.urgency == "critical" else "72h"
        if milestone in tender.alerted_milestones:
            continue

        text = _format_alert_text(tender, milestone, dl.label)
        ok, _ = await send_telegram_message(settings.telegram_bot_token, settings.telegram_chat_id, text)
        if ok:
            db.record_alert_milestone(tender.id, milestone)
            sent += 1
        else:
            errors += 1

    if sent == 0 and errors == 0:
        return 0, "Không có gói thầu nào mới chạm mốc cảnh báo ≤ 3 ngày / ≤ 24h."
    if errors:
        return sent, f"Đã gửi {sent} cảnh báo Telegram ({errors} lỗi gửi)."
    return sent, f"Đã gửi {sent} cảnh báo sắp hết hạn qua Telegram."
