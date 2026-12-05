"""Stage 4 — clean: apply ``rules/cleaning.yaml`` flags and pair refunds."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from bill2notion.models import Flag, Transaction
from bill2notion.rules import load_builtin

_FIELDS = {
    "status",
    "title",
    "platform_category",
    "counterparty",
    "payment_method",
    "direction",
    "remarks",
}
_OPS = ("equals", "in", "contains", "contains_any", "startswith", "regex")
_REFUND_ID_SEPARATORS = ("_", "*", "-")


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: Any
    platform: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> Condition:
        name = data.get("field")
        if name not in _FIELDS:
            raise ValueError(f"cleaning rule: unknown field {name!r}")
        ops = [op for op in _OPS if op in data]
        if len(ops) != 1:
            raise ValueError(f"cleaning rule on {name}: give exactly one of {_OPS}")
        op = ops[0]
        value = data[op]
        if op == "regex":
            value = re.compile(value)
        elif op in ("in", "contains_any"):
            value = tuple(value)
        return cls(field=name, op=op, value=value, platform=data.get("platform"))

    def matches(self, tx: Transaction) -> bool:
        if self.platform and tx.platform != self.platform:
            return False
        text = getattr(tx, self.field) or ""
        if self.op == "equals":
            return text == self.value
        if self.op == "in":
            return text in self.value
        if self.op == "contains":
            return self.value in text
        if self.op == "contains_any":
            return any(v in text for v in self.value)
        if self.op == "startswith":
            return text.startswith(self.value)
        return bool(self.value.search(text))


@dataclass
class CleaningRule:
    flag: str
    any_of: list[Condition] = field(default_factory=list)
    all_of: list[Condition] = field(default_factory=list)
    unless_flags: tuple[str, ...] = ()
    skip: bool = False
    direction: str | None = None
    category: str | None = None
    category_by_direction: dict[str, str] = field(default_factory=dict)
    pair_refund: bool = False
    exclude_from_model: bool = False
    description: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> CleaningRule:
        flag = data["flag"]
        if flag not in {f.value for f in Flag}:
            raise ValueError(f"cleaning rule: unknown flag {flag!r}")
        when = data.get("when") or {}
        return cls(
            flag=flag,
            any_of=[Condition.from_dict(c) for c in when.get("any") or []],
            all_of=[Condition.from_dict(c) for c in when.get("all") or []],
            unless_flags=tuple(data.get("unless_flags") or ()),
            skip=bool(data.get("skip")),
            direction=data.get("direction"),
            category=data.get("category"),
            category_by_direction=dict(data.get("category_by_direction") or {}),
            pair_refund=bool(data.get("pair_refund")),
            exclude_from_model=bool(data.get("exclude_from_model")),
            description=data.get("description", ""),
        )

    def matches(self, tx: Transaction) -> bool:
        if any(tx.has_flag(f) for f in self.unless_flags):
            return False
        if self.all_of and not all(c.matches(tx) for c in self.all_of):
            return False
        if self.any_of and not any(c.matches(tx) for c in self.any_of):
            return False
        return bool(self.any_of or self.all_of)


@dataclass
class CleaningRules:
    rules: list[CleaningRule]

    @classmethod
    def from_data(cls, data: dict) -> CleaningRules:
        return cls([CleaningRule.from_dict(r) for r in data.get("rules") or []])

    @classmethod
    def builtin(cls) -> CleaningRules:
        return cls.from_data(load_builtin("cleaning.yaml"))

    @classmethod
    def from_file(cls, path: str | Path) -> CleaningRules:
        return cls.from_data(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})

    @property
    def model_excluded_flags(self) -> set[str]:
        return {r.flag for r in self.rules if r.exclude_from_model}


@dataclass
class CleanResult:
    kept: list[Transaction]
    skipped: list[Transaction]
    flag_counts: Counter


def _apply_rule(rule: CleaningRule, tx: Transaction) -> None:
    tx.add_flag(rule.flag)
    if rule.direction:
        tx.direction = rule.direction
    category = rule.category or rule.category_by_direction.get(tx.direction)
    if category and tx.category is None:
        tx.category = category
        tx.classified_by = "cleaning"


def pair_refunds(transactions: list[Transaction]) -> int:
    """Link every refund row to the original purchase; returns pairs made."""
    originals = [t for t in transactions if not t.has_flag(Flag.REFUND)]
    by_order: dict[tuple[str, str], list[Transaction]] = {}
    by_id: dict[tuple[str, str], Transaction] = {}
    for tx in originals:
        if tx.merchant_order_id:
            by_order.setdefault((tx.platform, tx.merchant_order_id), []).append(tx)
        by_id[(tx.platform, tx.transaction_id)] = tx

    pairs = 0
    for refund in transactions:
        if not refund.has_flag(Flag.REFUND) or refund.linked_key:
            continue
        candidates = []
        if refund.merchant_order_id:
            candidates = by_order.get((refund.platform, refund.merchant_order_id), [])
        if not candidates:
            for sep in _REFUND_ID_SEPARATORS:
                base = refund.transaction_id.split(sep, 1)[0]
                if base != refund.transaction_id and (refund.platform, base) in by_id:
                    candidates = [by_id[(refund.platform, base)]]
                    break
        if not candidates:
            continue
        # Prefer the latest purchase before the refund that is large enough.
        eligible = [
            c
            for c in candidates
            if c.occurred_at <= refund.occurred_at and c.amount >= refund.amount
        ]
        original = max(eligible or candidates, key=lambda c: c.occurred_at)
        refund.linked_key = original.key
        original.add_flag(Flag.REFUNDED)
        pairs += 1
    return pairs


def clean(transactions: list[Transaction], rules: CleaningRules | None = None) -> CleanResult:
    rules = rules or CleaningRules.builtin()
    for tx in transactions:
        for rule in rules.rules:
            if rule.matches(tx):
                _apply_rule(rule, tx)
    if any(r.pair_refund for r in rules.rules):
        pair_refunds(transactions)

    skip_flags = {r.flag for r in rules.rules if r.skip}
    kept = [t for t in transactions if not any(t.has_flag(f) for f in skip_flags)]
    skipped = [t for t in transactions if any(t.has_flag(f) for f in skip_flags)]
    counts: Counter = Counter(flag for t in transactions for flag in t.flags)
    return CleanResult(kept=kept, skipped=skipped, flag_counts=counts)
