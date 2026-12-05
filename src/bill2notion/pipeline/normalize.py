"""Normalisation helpers: time with +08:00 offset, Decimal amounts, directions.

Both platforms export wall-clock times in China Standard Time (the WeChat
export says so explicitly: 本账单中所有时间均为UTC+08:00时间). We attach the
offset instead of guessing a time zone later, so Notion shows the bill time.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from bill2notion.models import CENT, Direction

CHINA_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
)

_DIRECTIONS = {
    "支出": Direction.EXPENSE.value,
    "收入": Direction.INCOME.value,
    "不计收支": Direction.NEUTRAL.value,
    "/": Direction.NEUTRAL.value,
    "": Direction.NEUTRAL.value,
}


def parse_datetime(text: str) -> str:
    """``"2024-08-13 12:34:56"`` -> ``"2024-08-13T12:34:56+08:00"``."""
    value = text.strip()
    for fmt in _DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(value, fmt)
        except ValueError:
            continue
        return parsed.replace(tzinfo=CHINA_TZ).isoformat()
    raise ValueError(f"时间无法解析：{value!r}")


def parse_amount(text: str) -> Decimal:
    """``"¥1,234.50"`` -> ``Decimal("1234.50")``; always non-negative."""
    value = text.strip().lstrip("¥￥").replace(",", "").strip()
    if not value:
        raise ValueError("金额为空")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"金额无法解析：{text!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"金额无法解析：{text!r}")
    return abs(amount).quantize(CENT)


def parse_direction(text: str) -> str:
    value = text.strip()
    if value in _DIRECTIONS:
        return _DIRECTIONS[value]
    raise ValueError(f"收/支 无法识别：{value!r}")


def clean_text(text: str | None) -> str:
    """Strip whitespace (WeChat/Alipay pad IDs with tabs) and map '/' to ''."""
    value = (text or "").strip()
    return "" if value == "/" else value
