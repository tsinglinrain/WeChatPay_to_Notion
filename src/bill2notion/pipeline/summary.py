"""``b2n summary``: what an agent should tell the user, without the raw bill."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from bill2notion.models import Direction, Flag, ParseResult, format_amount

TOP_MERCHANTS = 10
REVIEW_SAMPLE = 20


def summarize(result: ParseResult, push: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = [t for t in result.transactions if t.key not in result.updates]
    expense: dict[str, list[Decimal]] = defaultdict(list)
    income: dict[str, list[Decimal]] = defaultdict(list)
    merchants: dict[str, Decimal] = defaultdict(Decimal)
    for tx in rows:
        name = tx.category or "未分类"
        if tx.direction == Direction.EXPENSE.value:
            expense[name].append(tx.amount)
            merchants[tx.merchant or tx.counterparty or tx.title] += tx.amount
        elif tx.direction == Direction.INCOME.value:
            income[name].append(tx.amount)

    def table(groups: dict[str, list[Decimal]]) -> list[dict[str, Any]]:
        items = [
            {"category": k, "amount": format_amount(sum(v, Decimal(0))), "count": len(v)}
            for k, v in groups.items()
        ]
        return sorted(items, key=lambda i: -Decimal(i["amount"]))

    total_expense = sum((a for v in expense.values() for a in v), Decimal(0))
    total_income = sum((a for v in income.values() for a in v), Decimal(0))
    refunds = sum((t.amount for t in rows if t.has_flag(Flag.REFUND)), Decimal(0))
    flags = Counter(flag for t in rows for flag in t.flags)
    review = [t for t in rows if t.has_flag(Flag.NEEDS_REVIEW)]

    summary: dict[str, Any] = {
        "source": result.source.to_dict(),
        "rows": {
            "new": len(rows),
            "updated": len(result.updates),
            "duplicates_skipped": len(result.duplicates),
            "not_written": len(result.skipped),
            "needs_review": len(review),
        },
        "flags": dict(flags),
        "skipped_by_flag": dict(Counter(f for t in result.skipped for f in t.flags)),
        "totals": {
            "expense": format_amount(total_expense),
            "income": format_amount(total_income),
            "refunds": format_amount(refunds),
            "net_expense": format_amount(total_expense - refunds),
        },
        "expense_by_category": table(expense),
        "income_by_category": table(income),
        "top_merchants": [
            {"merchant": k, "amount": format_amount(v)}
            for k, v in sorted(merchants.items(), key=lambda kv: -kv[1])[:TOP_MERCHANTS]
        ],
        "needs_review": [
            {
                "date": t.date,
                "title": t.display_title(),
                "counterparty": t.counterparty,
                "amount": format_amount(t.amount),
            }
            for t in review[:REVIEW_SAMPLE]
        ],
        "unknown_merchants_left": len(result.unknown_merchants),
        "warnings": result.warnings,
    }
    if push:
        summary["push"] = push
    return summary
