"""Read and write the merchant rules database (Bill2Notion · 商户规则)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from bill2notion.models import ParseResult
from bill2notion.notion.client import NotionClient, NotionError, page_values
from bill2notion.notion.schema import FIELD_LABELS, MATCH_LABELS, SOURCE_LABELS
from bill2notion.pipeline.classify import MerchantRule

log = logging.getLogger("bill2notion.rules")


def rule_from_page(page: dict) -> MerchantRule | None:
    values = page_values(page)
    try:
        rule = MerchantRule.from_dict(
            {
                "pattern": values.get("Pattern"),
                "match": values.get("Match"),
                "field": values.get("Field"),
                "merchant": values.get("Merchant"),
                "category": values.get("Category"),
                "source": values.get("Source"),
                "enabled": values.get("Enabled", True)
                if values.get("Enabled") is not None
                else True,
                "hits": values.get("Hits") or 0,
            },
            default_source="user",
        )
    except ValueError as exc:
        log.warning("ignoring invalid rule %r: %s", values.get("Pattern"), exc)
        return None
    rule.page_id = page.get("id")
    return rule


def read_rules(client: NotionClient, data_source_id: str) -> list[MerchantRule]:
    """User and agent rules (built-in rules ship with the package)."""
    rules = []
    for page in client.query(data_source_id):
        rule = rule_from_page(page)
        if rule and rule.source != "builtin":
            rules.append(rule)
    return rules


def rule_properties(rule: MerchantRule) -> dict[str, Any]:
    props: dict[str, Any] = {
        "Pattern": {"title": [{"text": {"content": rule.pattern}}]},
        "Match": {"select": {"name": MATCH_LABELS[rule.match]}},
        "Field": {"select": {"name": FIELD_LABELS[rule.field]}},
        "Merchant": {"rich_text": [{"text": {"content": rule.merchant}}] if rule.merchant else []},
        "Source": {"select": {"name": SOURCE_LABELS[rule.source]}},
        "Hits": {"number": rule.hits},
        "Enabled": {"checkbox": rule.enabled},
    }
    if rule.category:
        props["Category"] = {"select": {"name": rule.category}}
    return props


def push_rules(
    client: NotionClient, data_source_id: str, out_dir: Path, result: ParseResult
) -> dict[str, Any]:
    """Save new agent rules (from ``b2n apply``) and bump Hits of matched rules."""
    from bill2notion.workspace import NEW_RULES, read_json

    existing = {r.identity: r for r in read_rules(client, data_source_id)}
    created, updated, failed = 0, 0, []
    new_rules_path = out_dir / NEW_RULES
    new_rules = (
        [MerchantRule.from_dict(r, "agent") for r in read_json(new_rules_path)]
        if new_rules_path.exists()
        else []
    )
    hits: dict[tuple, int] = {}
    for tx in result.transactions:
        if tx.classified_by in ("user", "agent") and tx.matched_rule:
            ident = tuple(tx.matched_rule)
            hits[ident] = hits.get(ident, 0) + 1

    for rule in new_rules:
        if rule.identity in existing:
            continue  # the same rule exists (maybe edited by the user): keep theirs
        rule.hits = hits.pop(rule.identity, 0)
        try:
            client.create_page(data_source_id, rule_properties(rule))
            created += 1
        except NotionError as err:
            failed.append({"pattern": rule.pattern, **err.to_dict()})

    for ident, count in hits.items():
        rule = existing.get(ident)
        if not rule or not rule.page_id:
            continue
        try:
            client.update_page(rule.page_id, properties={"Hits": {"number": rule.hits + count}})
            updated += 1
        except NotionError as err:
            failed.append({"pattern": rule.pattern, **err.to_dict()})
    return {"created": created, "hits_updated": updated, "failed": failed}


def apply_learned(client: NotionClient, data_source_id: str, proposals: list) -> dict[str, Any]:
    """Write the rules ``b2n learn`` proposed (``learn.Proposal``) as user rules."""
    created, updated, failed = 0, 0, []
    for proposal in proposals:
        rule = proposal.rule()
        try:
            if proposal.action == "update" and proposal.page_id:
                props = {
                    "Category": {"select": {"name": rule.category}},
                    "Source": {"select": {"name": SOURCE_LABELS["user"]}},
                    "Enabled": {"checkbox": True},
                }
                if rule.merchant:
                    props["Merchant"] = {"rich_text": [{"text": {"content": rule.merchant}}]}
                client.update_page(proposal.page_id, properties=props)
                updated += 1
            else:
                client.create_page(data_source_id, rule_properties(rule))
                created += 1
        except NotionError as err:
            failed.append({"counterparty": proposal.counterparty, **err.to_dict()})
    return {"created": created, "updated": updated, "failed": failed}
