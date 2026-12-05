"""Adapter base class: locate the header row and map rows to Transaction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from bill2notion.errors import B2NError
from bill2notion.models import Direction, Flag, Transaction
from bill2notion.pipeline.normalize import (
    clean_text,
    parse_amount,
    parse_datetime,
    parse_direction,
)

HEADER_FIRST_CELL = "交易时间"
_PERIOD_RE = re.compile(
    r"起始时间：\[(\d{4}-\d{2}-\d{2})[^\]]*\]\s*终止时间：\[(\d{4}-\d{2}-\d{2})"
)

# Logical field names every adapter maps to its own column titles.
LOGICAL_FIELDS = (
    "occurred_at",
    "platform_category",
    "counterparty",
    "title",
    "direction",
    "amount",
    "payment_method",
    "status",
    "transaction_id",
    "merchant_order_id",
    "remarks",
)


@dataclass
class AdapterOutput:
    transactions: list[Transaction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    period: tuple[str, str] | None = None


class Adapter:
    platform: str = ""
    display_name: str = ""
    email_sender: str = ""
    file_prefix: str = ""
    columns: dict[str, str] = {}

    # ------------------------------------------------------------------
    def find_header(self, rows: list[list[str]]) -> int:
        for index, row in enumerate(rows):
            if row and row[0].strip() == HEADER_FIRST_CELL:
                return index
        raise B2NError(
            "unsupported_format",
            "没有找到以“交易时间”开头的表头行",
            "请上传微信/支付宝官方导出的原始账单，不要修改表头",
        )

    def parse_period(self, rows: list[list[str]], header_index: int) -> tuple[str, str] | None:
        text = "\n".join(cell for row in rows[:header_index] for cell in row if cell)
        match = _PERIOD_RE.search(text)
        if not match:
            return None
        try:
            start, end = (date.fromisoformat(g) for g in match.groups())
        except ValueError:
            return None  # e.g. the sample file's "2023-02-31"
        return (start.isoformat(), end.isoformat())

    def parse(self, rows: list[list[str]]) -> AdapterOutput:
        header_index = self.find_header(rows)
        header = [cell.strip() for cell in rows[header_index]]
        missing = [col for col in self.columns.values() if col not in header]
        if missing:
            raise B2NError(
                "unsupported_format",
                f"{self.display_name} 账单缺少列：{'、'.join(missing)}",
                "可能是旧版或第三方导出的账单格式，请重新从官方渠道导出",
            )
        output = AdapterOutput(period=self.parse_period(rows, header_index))
        for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
            if not any(cell.strip() for cell in row):
                continue
            raw = {
                name: (row[i].strip() if i < len(row) else "")
                for i, name in enumerate(header)
                if name
            }
            if raw.get(HEADER_FIRST_CELL, "").startswith("-"):
                continue  # trailing separator line in some exports
            try:
                tx = self.to_transaction(raw, output.warnings, offset)
            except ValueError as exc:
                output.warnings.append(f"第 {offset} 行{exc}，已跳过")
                continue
            output.transactions.append(tx)

        if output.period is None and output.transactions:
            dates = sorted(t.date for t in output.transactions)
            output.period = (dates[0], dates[-1])
        return output

    # ------------------------------------------------------------------
    def column(self, raw: dict[str, str], logical: str) -> str:
        return raw.get(self.columns[logical], "")

    def to_transaction(self, raw: dict[str, str], warnings: list[str], line: int) -> Transaction:
        transaction_id = clean_text(self.column(raw, "transaction_id"))
        if not transaction_id:
            raise ValueError("缺少交易单号")
        occurred_at = parse_datetime(self.column(raw, "occurred_at"))
        amount = parse_amount(self.column(raw, "amount"))

        flags: list[str] = []
        direction_text = self.column(raw, "direction")
        try:
            direction = parse_direction(direction_text)
        except ValueError:
            direction = Direction.NEUTRAL.value
            flags.append(Flag.NEEDS_REVIEW.value)
            warnings.append(
                f"第 {line} 行收/支“{direction_text}”无法识别，按不计收支处理并标记 needs_review"
            )

        return Transaction(
            platform=self.platform,
            transaction_id=transaction_id,
            occurred_at=occurred_at,
            direction=direction,
            amount=amount,
            title=clean_text(self.column(raw, "title")),
            counterparty=clean_text(self.column(raw, "counterparty")),
            merchant_order_id=clean_text(self.column(raw, "merchant_order_id")) or None,
            platform_category=clean_text(self.column(raw, "platform_category")),
            payment_method=clean_text(self.column(raw, "payment_method")),
            status=clean_text(self.column(raw, "status")),
            remarks=clean_text(self.column(raw, "remarks")),
            flags=flags,
            raw=raw,
        )
