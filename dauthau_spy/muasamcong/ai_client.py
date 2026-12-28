"""Optional OpenAI-compatible JSON client for HSMT/tender analysis (ported from aiClient.js)."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def get_ai_config() -> dict[str, Any]:
    api_key = (os.getenv("OPENAI_API_KEY") or os.getenv("AI_API_KEY") or "").strip()
    base_url = (
        os.getenv("OPENAI_BASE_URL") or os.getenv("AI_BASE_URL") or "https://api.openai.com/v1"
    ).strip().rstrip("/")
    model = (os.getenv("OPENAI_MODEL") or os.getenv("AI_MODEL") or "gpt-4o-mini").strip()
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "configured": bool(api_key),
    }


def extract_json_object(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("AI trả về nội dung trống.")
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    match = _FENCED_JSON_RE.search(raw)
    if match:
        parsed = json.loads(match.group(1).strip())
        if isinstance(parsed, dict):
            return parsed

    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        parsed = json.loads(raw[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"AI không trả JSON hợp lệ: {raw[:200]}")


async def chat_json(
    *,
    system: str,
    user: str,
    temperature: float = 0.2,
    timeout: float = 180.0,
) -> dict[str, Any]:
    config = get_ai_config()
    if not config["configured"]:
        raise RuntimeError(
            "Chưa cấu hình AI. Thêm OPENAI_API_KEY (và tùy chọn OPENAI_BASE_URL, OPENAI_MODEL)."
        )

    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": f"{user}\n\nChỉ trả về đúng 1 JSON object hợp lệ, không giải thích thêm.",
        },
    ]
    body: dict[str, Any] = {
        "model": config["model"],
        "temperature": temperature,
        "messages": messages,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {config['api_key']}",
    }
    url = f"{config['base_url']}/chat/completions"

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            url,
            json={**body, "response_format": {"type": "json_object"}},
            headers=headers,
        )
        if resp.status_code >= 400 and re.search(r"response_format|json_object|unsupported", resp.text, re.I):
            resp = await client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        payload = resp.json()

    content = payload.get("choices", [{}])[0].get("message", {}).get("content", "")
    return {
        "data": extract_json_object(content),
        "model": payload.get("model") or config["model"],
        "usage": payload.get("usage"),
    }
