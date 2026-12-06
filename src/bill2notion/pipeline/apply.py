"""Merge a model's classifications (classifications.json) into a ParseResult.

Validation (``b2n apply``):
* ``category`` must be an existing category, otherwise the whole file is
  rejected with the list of problems; new categories are never created;
* ``confidence`` below 0.7 sets no category and flags the rows ``needs_review``;
* ``save_rule`` with enough confidence produces a new agent rule; regex rules
  must compile.

Applying always starts from the pristine parse output, so re-running apply
with a corrected file gives the same result as running it once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.models import Flag, ParseResult
from bill2notion.pipeline.classify import MerchantRule, merchant_key, unknown_merchants

CONFIDENCE_THRESHOLD = 0.7


@dataclass
class Classification:
    counterparty: str
    category: str | None
    merchant: str | None = None
    confidence: float = 1.0
    save_rule: bool = False
    rule: dict[str, Any] | None = None


@dataclass
class ApplyReport:
    applied: int = 0
    rows_classified: int = 0
    low_confidence: list[str] = field(default_factory=list)
    direction_mismatch: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    not_classified: list[str] = field(default_factory=list)
    new_rules: list[MerchantRule] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "rows_classified": self.rows_classified,
            "low_confidence": self.low_confidence,
            "direction_mismatch": self.direction_mismatch,
            "ignored_unknown_counterparty": self.ignored,
            "not_classified": self.not_classified,
            "new_rules": [r.to_dict() for r in self.new_rules],
        }


def parse_classifications(data: Any) -> list[Classification]:
    if isinstance(data, dict):
        data = data.get("classifications") or data.get("items") or []
    if not isinstance(data, list):
        raise B2NError("bad_classifications", "classifications.json 应为数组", "格式见 SKILL.md")
    items: list[Classification] = []
    problems: list[str] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict) or not str(item.get("counterparty") or "").strip():
            problems.append(f"第 {index + 1} 项缺少 counterparty")
            continue
        try:
            confidence = float(item.get("confidence", 1.0))
        except (TypeError, ValueError):
            problems.append(f"第 {index + 1} 项 confidence 不是数字")
            continue
        items.append(
            Classification(
                counterparty=str(item["counterparty"]).strip(),
                category=(str(item["category"]).strip() if item.get("category") else None),
                merchant=(str(item["merchant"]).strip() if item.get("merchant") else None),
                confidence=confidence,
                save_rule=bool(item.get("save_rule")),
                rule=item.get("rule") if isinstance(item.get("rule"), dict) else None,
            )
        )
    if problems:
        raise B2NError(
            "invalid_classifications",
            "；".join(problems),
            "修正 classifications.json 后重新运行 b2n apply",
        )
    return items


def _validate(items: list[Classification], categories: Categories) -> dict[str, MerchantRule]:
    problems: list[str] = []
    rules: dict[str, MerchantRule] = {}
    for item in items:
        if item.category is not None and item.category not in categories:
            problems.append(f"“{item.counterparty}”的分类“{item.category}”不存在")
        if item.save_rule and item.confidence >= CONFIDENCE_THRESHOLD and item.category:
            spec = item.rule or {}
            try:
                rules[item.counterparty] = MerchantRule.from_dict(
                    {
                        "pattern": spec.get("pattern") or item.counterparty,
                        "match": spec.get("match") or "精确",
                        "field": spec.get("field") or "交易对方",
                        "merchant": item.merchant,
                        "category": item.category,
                        "source": "agent",
                    },
                    default_source="agent",
                )
            except ValueError as exc:
                problems.append(f"“{item.counterparty}”的规则无效：{exc}")
    if problems:
        raise B2NError(
            "invalid_classifications",
            "；".join(problems),
            f"只能使用这些分类：{'、'.join(categories)}。不要创建新分类；修正后重新运行 b2n apply",
        )
    return rules


def apply_classifications(
    result: ParseResult,
    items: list[Classification],
    categories: Categories,
    excluded_flags: set[str] | frozenset[str] = frozenset(),
) -> ApplyReport:
    report = ApplyReport()
    rules = _validate(items, categories)
    known = {m.counterparty for m in result.unknown_merchants}
    by_name = {item.counterparty: item for item in items}
    for name in by_name:
        if name not in known:
            report.ignored.append(name)

    for tx in result.transactions:
        name = merchant_key(tx)
        if name not in known or tx.category is not None:
            continue
        item = by_name.get(name)
        if item is None:
            tx.add_flag(Flag.NEEDS_REVIEW)
            continue
        if item.merchant:
            tx.merchant = item.merchant
        if item.category is None or item.confidence < CONFIDENCE_THRESHOLD:
            tx.add_flag(Flag.NEEDS_REVIEW)
            continue
        if not categories.fits(item.category, tx.direction):
            tx.add_flag(Flag.NEEDS_REVIEW)
            if name not in report.direction_mismatch:
                report.direction_mismatch.append(name)
            continue
        tx.category = item.category
        tx.classified_by = "model"
        tx.merchant = tx.merchant or tx.counterparty or None
        report.rows_classified += 1

    for item in items:
        if item.counterparty not in known:
            continue
        report.applied += 1
        if item.category is None or item.confidence < CONFIDENCE_THRESHOLD:
            report.low_confidence.append(item.counterparty)
    report.not_classified = sorted(known - set(by_name))
    report.new_rules = list(rules.values())
    remaining = unknown_merchants(
        [t for t in result.transactions if not t.has_flag(Flag.NEEDS_REVIEW)], excluded_flags
    )
    result.unknown_merchants = remaining
    return report
