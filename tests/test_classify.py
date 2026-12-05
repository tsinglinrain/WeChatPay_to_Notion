from decimal import Decimal

import pytest

from bill2notion.categories import Categories
from bill2notion.models import Transaction
from bill2notion.pipeline.classify import (
    MerchantRule,
    RuleSet,
    classify,
    load_rules_file,
    mask_numbers,
    unknown_merchants,
)
from bill2notion.pipeline.clean import CleaningRules
from bill2notion.pipeline.run import ParseOptions, parse_bill

CATS = Categories.preset()
EXCLUDED = CleaningRules.builtin().model_excluded_flags


def tx(
    counterparty="",
    title="",
    direction="expense",
    platform="wechatpay",
    platform_category="商户消费",
    txid="1",
    flags=None,
    amount="10",
):
    return Transaction(
        platform=platform,
        transaction_id=txid,
        occurred_at="2026-11-05T08:00:00+08:00",
        direction=direction,
        amount=Decimal(amount),
        title=title,
        counterparty=counterparty,
        platform_category=platform_category,
        flags=list(flags or []),
    )


def run(*txs, rules=None):
    ruleset = rules or RuleSet.builtin()
    classify(list(txs), ruleset, CATS, EXCLUDED)
    return txs


def test_builtin_brand_rule():
    (t,) = run(tx("肯德基", "KFC_PREWX0001"))
    assert t.category == "餐饮" and t.merchant == "肯德基" and t.classified_by == "builtin"
    assert t.matched_rule == ["counterparty", "regex", "肯德基|KFC"]


def test_builtin_order_specific_first():
    (t,) = run(tx("哔哩哔哩", "大会员月卡"))
    assert t.category == "订阅会员"
    (t,) = run(tx("哔哩哔哩", "某收藏集"))
    assert t.category == "娱乐"


def test_generic_restaurant_rule_keeps_counterparty_as_merchant():
    (t,) = run(tx("无锡某某餐饮管理有限公司", "点餐"))
    assert t.category == "餐饮" and t.merchant == "无锡某某餐饮管理有限公司"


def test_user_rule_beats_agent_beats_builtin():
    rules = RuleSet.builtin().with_rules(
        [
            MerchantRule("肯德基", "exact", "counterparty", "KFC", "交通", source="agent"),
            MerchantRule(
                "肯德", "contains", "counterparty", "肯德基（公司）", "娱乐", source="user"
            ),
        ]
    )
    (t,) = run(tx("肯德基"), rules=rules)
    assert t.category == "娱乐" and t.classified_by == "user"


def test_exact_beats_contains_within_user_rules():
    rules = RuleSet(
        [
            MerchantRule("面馆", "contains", "counterparty", None, "娱乐", source="user"),
            MerchantRule("某某面馆", "exact", "counterparty", "某某面馆", "餐饮", source="user"),
        ]
    )
    (t,) = run(tx("某某面馆"), rules=rules)
    assert t.category == "餐饮"


def test_platform_map_is_weak_fallback_for_alipay_only():
    (a,) = run(tx("某工作室", "服务", platform="alipay", platform_category="文化休闲"))
    assert a.category == "娱乐" and a.classified_by == "platform"
    (w,) = run(tx("某工作室", "服务", platform="wechatpay", platform_category="商户消费"))
    assert w.category is None


def test_category_must_fit_direction():
    (t,) = run(
        tx("某工作室", "x", direction="income", platform="alipay", platform_category="文化休闲")
    )
    assert t.category is None  # 娱乐 is an expense category


def test_deleted_category_disables_rule():
    cats = CATS.restricted_to([c for c in CATS if c != "餐饮"])
    t = tx("肯德基")
    classify([t], RuleSet.builtin(), cats, EXCLUDED)
    assert t.category is None and t.merchant == "肯德基"


def test_p2p_rows_only_use_user_rules():
    rules = RuleSet.builtin().with_rules(
        [MerchantRule("房东", "exact", "counterparty", "房东", "居住", source="user")]
    )
    a, b = run(
        tx("房东", flags=["p2p_transfer"]),
        tx("超市老板", flags=["p2p_transfer"], txid="2"),
        rules=rules,
    )
    assert a.category == "居住"
    assert b.category is None  # builtin 超市 rule ignored for a personal transfer
    assert unknown_merchants([a, b], EXCLUDED) == []  # never shown to a model


def test_unknown_merchants_aggregation():
    rows = [
        tx("杭州某某有限公司", "订单20240813123456789", txid="1", amount="10"),
        tx("杭州某某有限公司", "订单20240813123456790", txid="2", amount="5.5"),
        tx("杭州某某有限公司", "另一商品", txid="3", amount="1"),
        tx("杭州某某有限公司", "第四个", txid="4", amount="1"),
        tx("", "某商品", txid="5"),
    ]
    merchants = unknown_merchants(rows)
    first = merchants[0]
    assert first.counterparty == "杭州某某有限公司" and first.count == 4
    assert first.total_amount == Decimal("17.5")
    assert len(first.sample_titles) == 3
    assert "20240813123456789" not in "".join(first.sample_titles)  # order numbers masked
    assert merchants[1].counterparty == "某商品"  # no counterparty: grouped by title


def test_mask_numbers():
    assert mask_numbers("KFC_PREWX10012704271799788405162") == "KFC_PREWX…"
    assert mask_numbers("3号窗口") == "3号窗口"


def test_invalid_regex_rule_rejected():
    with pytest.raises(ValueError):
        MerchantRule("([", "regex")


def test_rules_file_formats(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(
        """{"categories": ["餐饮", "交通"], "rules": [
            {"Pattern": "某某面馆", "Match": "精确", "Field": "交易对方", "Merchant": "面馆", "Category": "餐饮", "Source": "agent", "Enabled": "__YES__"},
            {"Pattern": "地铁", "Match": "包含", "Field": "商品说明", "Category": "交通"},
            {"Pattern": "x", "Source": "内置"}
        ]}""",
        encoding="utf-8",
    )
    rules, categories = load_rules_file(path)
    assert categories == ["餐饮", "交通"]
    assert [(r.pattern, r.match, r.field, r.source) for r in rules] == [
        ("某某面馆", "exact", "counterparty", "agent"),
        ("地铁", "contains", "title", "user"),
    ]


def test_fixture_classification_end_to_end(fixtures_dir):
    result = parse_bill(fixtures_dir / "alipay_cases.csv", ParseOptions(existing={}))
    by_id = {t.transaction_id: t for t in result.transactions}
    assert by_id["20240820000000000001"].category == "日用"  # platform map 日用百货
    assert by_id["20240818000000000002"].category == "交通"  # builtin 地铁
    assert by_id["20240818000000000010"].category == "娱乐"  # builtin 哔哩哔哩
    assert by_id["20240819000000000004_R1"].category == "退款"
    assert [m.counterparty for m in result.unknown_merchants] == [
        "某某工作室"
    ] or result.unknown_merchants == []
