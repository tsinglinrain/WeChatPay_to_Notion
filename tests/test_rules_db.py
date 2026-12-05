from decimal import Decimal

from bill2notion.models import ParseResult, SourceInfo, Transaction
from bill2notion.notion.init import init_databases
from bill2notion.notion.rules_db import push_rules, read_rules, rule_properties
from bill2notion.pipeline.classify import MerchantRule
from bill2notion.workspace import NEW_RULES, write_json


def test_read_write_rules(fake, client, tmp_path):
    refs = init_databases(client, fake.add_parent_page())
    rules_ds = refs["rules"].data_source_id
    user_rule = MerchantRule(
        "某某面馆", "exact", "counterparty", "面馆", "餐饮", source="user", hits=2
    )
    client.create_page(rules_ds, rule_properties(user_rule))
    client.create_page(rules_ds, rule_properties(MerchantRule("x", source="builtin")))

    rules = read_rules(client, rules_ds)
    assert len(rules) == 1  # built-in rows in Notion are ignored (they ship with the package)
    (rule,) = rules
    assert (rule.pattern, rule.match, rule.field, rule.source, rule.category, rule.hits) == (
        "某某面馆",
        "exact",
        "counterparty",
        "user",
        "餐饮",
        2,
    )
    assert rule.page_id

    # push: a new agent rule is created, the matched user rule's Hits bumped
    write_json(
        tmp_path / NEW_RULES,
        [MerchantRule("某店", "exact", "counterparty", "某店", "购物", source="agent").to_dict()],
    )
    t = Transaction(
        "wechatpay",
        "1",
        "2026-11-05T08:00:00+08:00",
        "expense",
        Decimal("1"),
        counterparty="某某面馆",
        category="餐饮",
        classified_by="user",
        matched_rule=["counterparty", "exact", "某某面馆"],
    )
    result = ParseResult(source=SourceInfo("a", "wechatpay"), transactions=[t])
    report = push_rules(client, rules_ds, tmp_path, result)
    assert report == {"created": 1, "hits_updated": 1, "failed": []}
    rules = {r.pattern: r for r in read_rules(client, rules_ds)}
    assert rules["某某面馆"].hits == 3
    assert rules["某店"].source == "agent" and rules["某店"].enabled

    # pushing again does not duplicate the rule
    push_rules(client, rules_ds, tmp_path, ParseResult(source=SourceInfo("a", "wechatpay")))
    assert len(read_rules(client, rules_ds)) == 2
