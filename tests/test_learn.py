"""b2n learn: categories fixed in Notion become user rules (offline, fake Notion)."""

import itertools
from decimal import Decimal

from bill2notion.categories import Categories
from bill2notion.models import Transaction
from bill2notion.notion.client import page_values
from bill2notion.notion.rules_db import read_rules
from bill2notion.pipeline.classify import MerchantRule, RuleSet, classify
from bill2notion.pipeline.learn import propose
from test_cli import bill, direct, isolated, run  # noqa: F401  (fixtures)

CATS = Categories.preset()
IDS = itertools.count(1)


def tx(counterparty, category, *, direction="expense", flags=(), merchant=None):
    return Transaction(
        "wechatpay",
        str(next(IDS)),
        "2026-11-20T12:00:00+08:00",
        direction,
        Decimal("10"),
        title="商品",
        counterparty=counterparty,
        category=category,
        flags=list(flags),
        merchant=merchant,
    )


def test_majority_category_becomes_a_rule():
    rows = [tx("某某工作室", "日用"), tx("某某工作室", "日用"), tx("某某工作室", "餐饮")]
    report = propose(rows, [], CATS)
    (p,) = report.proposals
    assert (p.action, p.counterparty, p.category, p.rows, p.agreeing) == (
        "create",
        "某某工作室",
        "日用",
        3,
        2,
    )
    assert p.rules_give is None
    rule = p.rule()
    assert (rule.match, rule.field, rule.source) == ("exact", "counterparty", "user")


def test_no_majority_is_reported_not_learned():
    report = propose([tx("某店", "日用"), tx("某店", "餐饮")], [], CATS)
    assert report.proposals == []
    assert report.no_majority == [{"counterparty": "某店", "categories": {"日用": 1, "餐饮": 1}}]


def test_rows_the_rules_already_get_right_are_ignored():
    # 中国移动 → 通讯网络 by a built-in rule.
    report = propose([tx("中国移动", "通讯网络")], [], CATS)
    assert report.proposals == []


def test_user_overrides_a_builtin_rule():
    (p,) = propose([tx("中国移动", "日用")], [], CATS).proposals
    assert p.category == "日用" and p.rules_give == "通讯网络"


def test_existing_rule_is_updated_not_duplicated():
    agent = MerchantRule(
        "某店", "exact", "counterparty", "某店", "餐饮", source="agent", page_id="p1"
    )
    disabled = MerchantRule(
        "旧店", "exact", "counterparty", None, "日用", source="user", enabled=False, page_id="p2"
    )
    report = propose([tx("某店", "购物"), tx("旧店", "日用")], [agent, disabled], CATS)
    by_name = {p.counterparty: p for p in report.proposals}
    assert by_name["某店"].action == "update" and by_name["某店"].previous_category == "餐饮"
    assert by_name["某店"].page_id == "p1" and by_name["某店"].merchant == "某店"
    # a disabled rule with the right category is re-enabled rather than duplicated
    assert by_name["旧店"].action == "update" and by_name["旧店"].page_id == "p2"


def test_transfers_refunds_and_odd_rows_are_skipped():
    rows = [
        tx("张三", "红包转账", flags=["p2p_transfer"]),
        tx("某店", "退款", direction="income", flags=["refund"]),
        tx("某店", None),
        tx("", "日用"),
        tx("某店", "不存在的分类"),
        tx("收入方", "餐饮", direction="income"),  # an expense category on an income row
    ]
    report = propose(rows, [], CATS)
    assert report.proposals == [] and report.rows_used == 1


def test_min_rows():
    rows = [tx("某店", "日用")]
    assert propose(rows, [], CATS, min_rows=2).proposals == []
    assert len(propose(rows, [], CATS, min_rows=1).proposals) == 1


def test_learn_end_to_end(capsys, fake, direct, bill):  # noqa: F811
    parent = fake.add_parent_page()
    code, out = run(capsys, "init", "--parent", parent)
    bills_ds = out["databases"]["bills"]["data_source_id"]
    rules_ds = out["databases"]["rules"]["data_source_id"]
    run(capsys, "parse", bill, "--no-model", "--out", "out")
    run(capsys, "push", "out")

    # The user fixes the row the import could not classify.
    page = next(p for p in fake.rows(bills_ds) if "needs_review" in page_values(p)["Flags"])
    counterparty = page_values(page)["Counterparty"]
    direct.update_page(
        page["id"],
        properties={"Category": {"select": {"name": "购物"}}, "Flags": {"multi_select": []}},
    )

    code, out = run(capsys, "learn", "--days", "36500")
    assert code == 0
    assert [(p["counterparty"], p["category"]) for p in out["proposals"]] == [
        (counterparty, "购物")
    ]
    assert "applied" not in out and out["next"]
    assert fake.rows(rules_ds) == []  # nothing is written without --apply

    code, out = run(capsys, "learn", "--days", "36500", "--only", "别的商户", "--apply")
    assert out["proposals"] == [] and out["applied"]["created"] == 0

    code, out = run(capsys, "learn", "--days", "36500", "--apply")
    assert out["applied"] == {"created": 1, "updated": 0, "failed": []}
    (rule,) = [page_values(p) for p in fake.rows(rules_ds)]
    assert (rule["Pattern"], rule["Category"], rule["Source"], rule["Match"]) == (
        counterparty,
        "购物",
        "用户",
        "精确",
    )

    # Learned: nothing left to propose, and the next import uses the rule.
    code, out = run(capsys, "learn", "--days", "36500")
    assert out["proposals"] == []
    later = tx(counterparty, None)
    classify([later], RuleSet.builtin().with_rules(read_rules(direct, rules_ds)), CATS)
    assert later.category == "购物" and later.classified_by == "user"


def test_learn_without_token(capsys):
    code, out = run(capsys, "learn")
    assert code == 2 and out["error"]["code"] == "no_token"
