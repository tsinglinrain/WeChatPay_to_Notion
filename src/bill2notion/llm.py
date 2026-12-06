"""Optional model classification for the CLI (no agent around).

Talks to any OpenAI-compatible ``/chat/completions`` endpoint (OpenAI, a
local Ollama, vLLM, ...) configured by environment variables:

    B2N_LLM_BASE_URL   e.g. http://localhost:11434/v1
    B2N_LLM_MODEL      e.g. qwen2.5:7b
    B2N_LLM_API_KEY    optional

Only the counterparty, masked sample titles and the direction are sent:
no amounts, order numbers, accounts or personal transfers (those never reach
``unknown_merchants``). The answer goes through the same validation as an
agent's classifications.json (``b2n apply``); categories the model invents are
dropped instead of failing the whole run.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.models import DIRECTION_LABELS, UnknownMerchant

BATCH_SIZE = 40
TIMEOUT_S = 120

SYSTEM_PROMPT = """你是记账助手，为中国移动支付账单里的商户归类。
只能从给定的分类列表中选择，不确定时 category 填 null 或给出较低的 confidence。
支出只能用支出分类，收入只能用收入分类。
只输出 JSON：{"classifications": [{"counterparty": 原样复制, "merchant": 简短的商户/品牌名,
"category": 分类或 null, "confidence": 0 到 1, "save_rule": 该商户以后会反复出现时为 true}]}"""


@dataclass
class LLMConfig:
    base_url: str
    model: str
    api_key: str | None = None

    @classmethod
    def from_env(cls) -> LLMConfig | None:
        base_url = os.environ.get("B2N_LLM_BASE_URL", "").strip()
        model = os.environ.get("B2N_LLM_MODEL", "").strip()
        if not base_url or not model:
            return None
        return cls(base_url.rstrip("/"), model, os.environ.get("B2N_LLM_API_KEY") or None)


def _prompt(merchants: list[UnknownMerchant], categories: Categories) -> str:
    kinds = categories.by_kind()
    items = [
        {
            "counterparty": m.counterparty,
            "sample_titles": m.sample_titles,
            "direction": DIRECTION_LABELS.get(m.direction, m.direction),
            "count": m.count,
        }
        for m in merchants
    ]
    return json.dumps(
        {
            "支出分类": kinds.get("expense", []) + kinds.get("other", []),
            "收入分类": kinds.get("income", []) + kinds.get("other", []),
            "商户": items,
        },
        ensure_ascii=False,
    )


def _post(config: LLMConfig, body: dict[str, Any]) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    request = urllib.request.Request(
        f"{config.base_url}/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise B2NError(
            "llm_failed",
            f"模型接口返回 HTTP {exc.code}",
            "检查 B2N_LLM_BASE_URL / B2N_LLM_MODEL / B2N_LLM_API_KEY",
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise B2NError(
            "llm_unreachable", f"连不上模型接口：{reason}", "检查 B2N_LLM_BASE_URL 是否可访问"
        ) from None
    except json.JSONDecodeError:
        raise B2NError("llm_bad_response", "模型接口返回的不是 JSON") from None


def _content_json(reply: dict[str, Any]) -> Any:
    try:
        content = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise B2NError("llm_bad_response", "模型接口返回格式不是 chat/completions") from None
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1 :] if "\n" in text else text
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start : end + 1] if start >= 0 else text)
    except json.JSONDecodeError:
        raise B2NError(
            "llm_bad_response", "模型没有输出合法 JSON", "换一个更强的模型再试"
        ) from None


def sanitize(items: Any, merchants: list[UnknownMerchant], categories: Categories) -> list[dict]:
    """Keep only well-formed answers about known merchants with valid categories."""
    if isinstance(items, dict):
        items = items.get("classifications") or []
    known = {m.counterparty: m for m in merchants}
    result = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("counterparty") not in known:
            continue
        merchant = known[item["counterparty"]]
        category = item.get("category")
        if category not in categories or not categories.fits(category, merchant.direction):
            category = None
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        result.append(
            {
                "counterparty": merchant.counterparty,
                "merchant": str(item.get("merchant") or "").strip() or None,
                "category": category,
                "confidence": confidence if category else 0.0,
                "save_rule": bool(item.get("save_rule")) and category is not None,
            }
        )
    return result


def classify_merchants(
    merchants: list[UnknownMerchant], categories: Categories, config: LLMConfig
) -> list[dict]:
    answers: list[dict] = []
    for start in range(0, len(merchants), BATCH_SIZE):
        chunk = merchants[start : start + BATCH_SIZE]
        reply = _post(
            config,
            {
                "model": config.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": _prompt(chunk, categories)},
                ],
            },
        )
        answers += sanitize(_content_json(reply), chunk, categories)
    return answers
