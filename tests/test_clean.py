"""Every cleaning rule has sample rows in tests/builders.py (WECHAT_CASES / ALIPAY_CASES)."""

import pytest

from bill2notion.adapters import get_adapter
from bill2notion.ingest import load_bill
from bill2notion.pipeline.clean import CleaningRules, clean

from builders import alipay_expected_flags, wechat_expected_flags


def parsed(path):
    (table,) = load_bill(path)
    return get_adapter(table.platform).parse(table.rows).transactions


@pytest.fixture
def wechat(fixtures_dir):
    txs = parsed(fixtures_dir / "wechat_cases.xlsx")
    return txs, clean(txs)


@pytest.fixture
def alipay(fixtures_dir):
    txs = parsed(fixtures_dir / "alipay_cases.csv")
    return txs, clean(txs)


def by_id(txs):
    return {t.transaction_id: t for t in txs}


@pytest.mark.parametrize("platform", ["wechat", "alipay"])
def test_every_case_gets_its_designed_flag(platform, request):
    txs, _ = request.getfixturevalue(platform)
    expected = wechat_expected_flags() if platform == "wechat" else alipay_expected_flags()
    for tx in txs:
        flag = expected[tx.transaction_id]
        if flag is None:
            assert tx.flags == [], (tx.transaction_id, tx.flags)
        else:
            assert flag in tx.flags, (tx.transaction_id, tx.flags)


def test_closed_rows_are_skipped_and_counted(wechat, alipay):
    for txs, result in (wechat, alipay):
        assert all("closed" in t.flags for t in result.skipped)
        assert len(result.skipped) == 1
        assert result.flag_counts["closed"] == 1
        assert len(result.kept) == len(txs) - 1


def test_wechat_refund_pairs_with_original(wechat):
    txs, _ = wechat
    rows = by_id(txs)
    refund, original = rows["50300000000000000004"], rows["42000000000000000003"]
    assert refund.direction == "income"
    assert refund.category == "退款"
    assert refund.linked_key == original.key
    assert "refunded" in original.flags
    assert "refunded" not in refund.flags


def test_alipay_refund_pairs_and_becomes_income(alipay):
    txs, _ = alipay
    rows = by_id(txs)
    refund, original = rows["20240819000000000004_R1"], rows["20240819000000000004"]
    assert refund.direction == "income"  # was 不计收支
    assert refund.linked_key == original.key
    assert "refunded" in original.flags


def test_internal_transfer_and_credit_repayment_are_neutral(wechat, alipay):
    for txs, _ in (wechat, alipay):
        for tx in txs:
            if {"internal_transfer", "credit_repayment"} & set(tx.flags):
                assert tx.direction == "neutral"
                assert tx.category == "内部流转"


def test_p2p_income_goes_to_transfer_income_and_expense_stays_open(wechat, alipay):
    rows = by_id(wechat[0])
    assert rows["10000500000000000008"].category == "转账收入"
    assert rows["10000398000000000009"].category is None
    assert rows["10000398000000000009"].direction == "expense"
    assert by_id(alipay[0])["20240819000000000008"].direction == "expense"


def test_pending(alipay):
    rows = by_id(alipay[0])
    assert rows["20240819000000000009"].flags == ["pending"]


def test_p2p_flag_excluded_from_model():
    assert "p2p_transfer" in CleaningRules.builtin().model_excluded_flags


def test_rules_reject_unknown_field():
    with pytest.raises(ValueError):
        CleaningRules.from_data(
            {"rules": [{"flag": "closed", "when": {"any": [{"field": "nope", "equals": "x"}]}}]}
        )
