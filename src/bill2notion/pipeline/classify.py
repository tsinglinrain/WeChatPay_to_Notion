"""Stage 5 — classify by rules; summarise what is left for a model.

Match order: user rules → agent rules → built-in merchant rules → platform
category map (weak fallback, Alipay only). User/agent rules: exact before
contains (longest pattern first) before regex; built-in rules keep their file
order, so specific entries are listed first. Rows already categorised by a
cleaning rule are left alone; rows whose flags exclude them from the model
(personal transfers) are matched by user/agent rules only.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from bill2notion.categories import Categories
from bill2notion.models import Transaction, UnknownMerchant
from bill2notion.rules import load_builtin

SOURCES = ("user", "agent", "builtin")
MATCHES = ("exact", "contains", "regex")
FIELDS = ("counterparty", "title")

_MATCH_ALIASES = {"精确": "exact", "包含": "contains", "正则": "regex"}
_FIELD_ALIASES = {"交易对方": "counterparty", "商品说明": "title", "商品": "title"}
_SOURCE_ALIASES = {"用户": "user", "内置": "builtin", "agent": "agent", "Agent": "agent"}
_LONG_NUMBER = re.compile(r"\d{8,}")
MAX_SAMPLE_TITLES = 3


def _code(
    value: str | None, aliases: dict[str, str], allowed: tuple[str, ...], default: str
) -> str:
    if not value:
        return default
    value = str(value).strip()
    code = aliases.get(value, value.lower())
    if code not in allowed:
        raise ValueError(f"无效取值：{value!r}（可选：{'/'.join(allowed)}）")
    return code


@dataclass
class MerchantRule:
    pattern: str
    match: str = "contains"
    field: str = "counterparty"
    merchant: str | None = None
    category: str | None = None
    source: str = "builtin"
    enabled: bool = True
    hits: int = 0
    page_id: str | None = None
    _regex: re.Pattern | None = None

    def __post_init__(self) -> None:
        self.pattern = str(self.pattern).strip()
        if not self.pattern:
            raise ValueError("规则 Pattern 不能为空")
        if self.match == "regex":
            try:
                self._regex = re.compile(self.pattern)
            except re.error as exc:
                raise ValueError(f"正则无法编译：{self.pattern!r}（{exc}）") from exc

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_source: str = "builtin") -> MerchantRule:
        enabled = data.get("enabled", data.get("Enabled", True))
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() in ("true", "1", "yes", "__yes__", "是")
        return cls(
            pattern=data.get("pattern") or data.get("Pattern") or "",
            match=_code(
                data.get("match") or data.get("Match"), _MATCH_ALIASES, MATCHES, "contains"
            ),
            field=_code(
                data.get("field") or data.get("Field"), _FIELD_ALIASES, FIELDS, "counterparty"
            ),
            merchant=(data.get("merchant") or data.get("Merchant") or None),
            category=(data.get("category") or data.get("Category") or None),
            source=_code(
                data.get("source") or data.get("Source"), _SOURCE_ALIASES, SOURCES, default_source
            ),
            enabled=bool(enabled),
            hits=int(data.get("hits") or data.get("Hits") or 0),
            page_id=data.get("page_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "pattern": self.pattern,
            "match": self.match,
            "field": self.field,
            "merchant": self.merchant,
            "category": self.category,
            "source": self.source,
            "enabled": self.enabled,
            "hits": self.hits,
            "page_id": self.page_id,
        }

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.field, self.match, self.pattern)

    def matches(self, tx: Transaction) -> bool:
        text = getattr(tx, self.field) or ""
        if not text:
            return False
        if self.match == "exact":
            return text == self.pattern
        if self.match == "contains":
            return self.pattern in text
        return bool(self._regex and self._regex.search(text))


def _order_key(rule: MerchantRule) -> tuple:
    # Built-in rules keep their YAML order (specific rules are listed first);
    # user/agent rules: exact before contains before regex, longest first.
    if rule.source == "builtin":
        return (SOURCES.index(rule.source), 0, 0)
    return (SOURCES.index(rule.source), MATCHES.index(rule.match), -len(rule.pattern))


@dataclass
class RuleSet:
    rules: list[MerchantRule] = field(default_factory=list)
    platform_map: dict[str, dict[str, str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rules = sorted((r for r in self.rules if r.enabled), key=_order_key)

    @classmethod
    def builtin(cls) -> RuleSet:
        merchants = _optional_builtin("builtin_merchants.yaml") or {}
        mapping = _optional_builtin("platform_category_map.yaml") or {}
        rules = [MerchantRule.from_dict(r, "builtin") for r in merchants.get("rules") or []]
        for r in rules:
            r.source = "builtin"
        return cls(rules, {k: dict(v or {}) for k, v in mapping.items() if isinstance(v, dict)})

    def with_rules(self, extra: list[MerchantRule]) -> RuleSet:
        """User/agent rules (e.g. from the Notion rules database) on top of these."""
        seen = {(r.source, *r.identity) for r in extra}
        base = [r for r in self.rules if (r.source, *r.identity) not in seen]
        return RuleSet(base + list(extra), self.platform_map)

    def by_identity(self) -> dict[tuple[str, str, str], MerchantRule]:
        return {r.identity: r for r in self.rules if r.source in ("user", "agent")}


def _optional_builtin(name: str) -> Any:
    try:
        return load_builtin(name)
    except FileNotFoundError:
        return None


def load_rules_file(path: str | Path) -> tuple[list[MerchantRule], list[str] | None]:
    """Rules exported by the agent from the Notion rules database (MCP mode).

    Accepts ``[rule, ...]`` or ``{"rules": [...], "categories": [...]}``; rule
    keys may be the Notion property names (Pattern/Match/Field/...) with
    Chinese option labels. Rules without Source count as user rules.
    """
    text = Path(path).read_text(encoding="utf-8-sig")
    data = yaml.safe_load(text)  # YAML is a superset of JSON
    categories = None
    if isinstance(data, dict):
        categories = data.get("categories")
        data = data.get("rules") or data.get("results") or data.get("rows") or []
    rules: list[MerchantRule] = []
    for item in data or []:
        if not isinstance(item, dict):
            continue
        item = (
            {**item, **(item.get("properties") or {})}
            if isinstance(item.get("properties"), dict)
            else item
        )
        rule = MerchantRule.from_dict(item, default_source="user")
        if rule.source == "builtin":
            continue  # built-in rules come from the package itself
        rules.append(rule)
    return rules, categories


def classify(
    transactions: list[Transaction],
    ruleset: RuleSet,
    categories: Categories,
    excluded_flags: set[str] | frozenset[str] = frozenset(),
) -> Counter:
    """Fill merchant/category from rules in place; returns hit counts per rule identity."""
    hits: Counter = Counter()
    for tx in transactions:
        if tx.category is not None:
            continue
        restricted = any(tx.has_flag(f) for f in excluded_flags)
        for rule in ruleset.rules:
            if restricted and rule.source == "builtin":
                break
            if not rule.matches(tx):
                continue
            if tx.merchant is None and rule.merchant:
                tx.merchant = rule.merchant
            if rule.category and categories.fits(rule.category, tx.direction):
                tx.category = rule.category
                tx.classified_by = rule.source
                tx.matched_rule = list(rule.identity)
                hits[(rule.source, *rule.identity)] += 1
                break
        if tx.category is None and not restricted:
            mapped = ruleset.platform_map.get(tx.platform, {}).get(tx.platform_category)
            if mapped and categories.fits(mapped, tx.direction):
                tx.category = mapped
                tx.classified_by = "platform"
        if tx.category is not None and tx.merchant is None and tx.classified_by != "cleaning":
            tx.merchant = tx.counterparty or None
    return hits


def mask_numbers(text: str) -> str:
    """Hide long digit runs (order numbers, phone numbers) before showing a model."""
    return _LONG_NUMBER.sub("…", text)


def merchant_key(tx: Transaction) -> str:
    return tx.counterparty or tx.title


def unknown_merchants(
    transactions: list[Transaction], excluded_flags: set[str] | frozenset[str] = frozenset()
) -> list[UnknownMerchant]:
    groups: dict[str, list[Transaction]] = {}
    for tx in transactions:
        if tx.category is not None or any(tx.has_flag(f) for f in excluded_flags):
            continue
        key = merchant_key(tx)
        if key:
            groups.setdefault(key, []).append(tx)
    result: list[UnknownMerchant] = []
    for key, txs in groups.items():
        titles = list(
            dict.fromkeys(mask_numbers(t.title) for t in txs if t.title and t.title != key)
        )
        directions = Counter(t.direction for t in txs)
        platform_categories = list(
            dict.fromkeys(t.platform_category for t in txs if t.platform_category)
        )
        result.append(
            UnknownMerchant(
                counterparty=key,
                sample_titles=titles[:MAX_SAMPLE_TITLES],
                count=len(txs),
                total_amount=sum((t.amount for t in txs), Decimal("0")),
                direction=directions.most_common(1)[0][0],
                platform_categories=platform_categories[:MAX_SAMPLE_TITLES],
            )
        )
    result.sort(key=lambda m: (-m.count, -m.total_amount, m.counterparty))
    return result
