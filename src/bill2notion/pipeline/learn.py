"""``b2n learn`` — turn the categories the user fixed in Notion into rules.

For every counterparty in the recent ledger rows: if most of its categorised
rows share one category, and the current rules would not give that category
for them, propose a user rule ``counterparty == <name> → <category>``. If a
user/agent rule with the same pattern already exists it is updated instead
(category set, Source → 用户, re-enabled). Nothing is written until the user
confirms (``--apply``).

Rows of personal transfers, internal moves, repayments, refunds, closed and
pending trades are left out: their category comes from cleaning rules or is
the user's one-off choice, and personal names should not become rules.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

from bill2notion.categories import Categories
from bill2notion.models import Flag, Transaction
from bill2notion.pipeline.classify import MerchantRule, RuleSet, classify

SKIP_FLAGS = frozenset(
    {
        Flag.CLOSED.value,
        Flag.REFUND.value,
        Flag.INTERNAL_TRANSFER.value,
        Flag.CREDIT_REPAYMENT.value,
        Flag.P2P_TRANSFER.value,
        Flag.PENDING.value,
    }
)
MAX_LISTED = 20


@dataclass
class Proposal:
    action: str  # "create" | "update"
    counterparty: str
    category: str
    rows: int  # categorised rows of this counterparty in the window
    agreeing: int  # of which carry ``category``
    rules_give: str | None  # what the rules give for those rows today
    merchant: str | None = None
    previous_category: str | None = None  # of the rule being updated
    page_id: str | None = None

    def rule(self) -> MerchantRule:
        return MerchantRule(
            self.counterparty,
            "exact",
            "counterparty",
            merchant=self.merchant,
            category=self.category,
            source="user",
            page_id=self.page_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "counterparty": self.counterparty,
            "category": self.category,
            "rows": self.rows,
            "agreeing": self.agreeing,
            "rules_give": self.rules_give,
            "merchant": self.merchant,
            "previous_category": self.previous_category,
        }


@dataclass
class LearnReport:
    rows_scanned: int
    rows_used: int
    proposals: list[Proposal]
    no_majority: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows_scanned": self.rows_scanned,
            "rows_used": self.rows_used,
            "proposals": [p.to_dict() for p in self.proposals],
            "no_majority": self.no_majority[:MAX_LISTED],
        }


def _rules_give(tx: Transaction, ruleset: RuleSet, categories: Categories) -> str | None:
    probe = replace(tx, category=None, merchant=None, classified_by=None, matched_rule=None)
    classify([probe], ruleset, categories)
    return probe.category


def propose(
    rows: list[Transaction],
    notion_rules: list[MerchantRule],
    categories: Categories,
    *,
    min_rows: int = 1,
) -> LearnReport:
    """Compare the categories in Notion with what the rules give.

    ``rows`` are ledger rows as transactions (``category`` = what is in Notion
    now); ``notion_rules`` are the user/agent rules from the rules database,
    disabled ones included so that an existing rule is updated, not duplicated.
    """
    ruleset = RuleSet.builtin().with_rules(notion_rules)
    existing = {r.identity: r for r in notion_rules if r.source in ("user", "agent")}

    groups: dict[str, list[Transaction]] = {}
    for tx in rows:
        if not tx.counterparty or not tx.category or tx.category not in categories:
            continue
        if any(tx.has_flag(f) for f in SKIP_FLAGS):
            continue
        groups.setdefault(tx.counterparty, []).append(tx)

    proposals: list[Proposal] = []
    no_majority: list[dict[str, Any]] = []
    for counterparty, txs in groups.items():
        counts = Counter(t.category for t in txs)
        category, agreeing = counts.most_common(1)[0]
        if agreeing * 2 <= len(txs):
            no_majority.append({"counterparty": counterparty, "categories": dict(counts)})
            continue
        chosen = [t for t in txs if t.category == category]
        if agreeing < min_rows or not all(categories.fits(category, t.direction) for t in chosen):
            continue
        given = Counter(_rules_give(t, ruleset, categories) for t in chosen)
        if given.get(category, 0) == len(chosen):
            continue  # the rules already get these rows right
        rules_give = next((c for c, _ in given.most_common() if c != category), None)
        merchants = Counter(t.merchant for t in chosen if t.merchant)
        merchant = merchants.most_common(1)[0][0] if merchants else None
        rule = existing.get(("counterparty", "exact", counterparty))
        proposals.append(
            Proposal(
                action="update" if rule else "create",
                counterparty=counterparty,
                category=category,
                rows=len(txs),
                agreeing=agreeing,
                rules_give=rules_give,
                merchant=(rule.merchant if rule and rule.merchant else merchant),
                previous_category=rule.category if rule else None,
                page_id=rule.page_id if rule else None,
            )
        )
    proposals.sort(key=lambda p: (-p.agreeing, p.counterparty))
    no_majority.sort(key=lambda g: (-sum(g["categories"].values()), g["counterparty"]))
    return LearnReport(
        rows_scanned=len(rows),
        rows_used=sum(len(t) for t in groups.values()),
        proposals=proposals,
        no_majority=no_majority,
    )
