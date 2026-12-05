"""Identify which platform a bill table came from, by content not file name."""

from __future__ import annotations

from bill2notion.models import Platform

PREAMBLE_ROWS = 40


def _preamble_text(rows: list[list[str]]) -> str:
    parts: list[str] = []
    for row in rows[:PREAMBLE_ROWS]:
        parts.extend(cell for cell in row if cell)
    return "\n".join(parts)


def _header(rows: list[list[str]]) -> set[str]:
    for row in rows:
        if row and row[0].strip() == "交易时间":
            return {cell.strip() for cell in row}
    return set()


def detect_platform(rows: list[list[str]]) -> str | None:
    text = _preamble_text(rows)
    if "微信支付账单明细" in text:
        return Platform.WECHATPAY.value
    if "支付宝" in text and ("电子客户回单" in text or "交易明细" in text):
        return Platform.ALIPAY.value
    header = _header(rows)
    if {"交易单号", "商户单号"} <= header:
        return Platform.WECHATPAY.value
    if {"交易订单号", "商家订单号"} <= header:
        return Platform.ALIPAY.value
    return None
