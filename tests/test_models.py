from decimal import Decimal
from pathlib import Path

from bill2notion.models import (
    ParseResult,
    SourceInfo,
    Transaction,
    UnknownMerchant,
    json_schema,
    json_schema_text,
)

ROOT = Path(__file__).resolve().parents[1]


def make_tx(**kw) -> Transaction:
    base = dict(
        platform="wechatpay",
        transaction_id="4200001",
        occurred_at="2024-08-13T12:34:56+08:00",
        direction="expense",
        amount=Decimal("23.5"),
        title="午餐",
        counterparty="某某面馆",
    )
    base.update(kw)
    return Transaction(**base)


def test_key_and_amount_serialisation():
    tx = make_tx(transaction_id=" 4200001\t")
    assert tx.key == "wechatpay:4200001"
    data = tx.to_dict()
    assert data["amount"] == "23.50"
    assert data["key"] == "wechatpay:4200001"


def test_round_trip():
    tx = make_tx(flags=["refund"], linked_key="wechatpay:1", raw={"a": "b"})
    back = Transaction.from_dict(tx.to_dict())
    assert back == tx


def test_add_flag_is_idempotent():
    tx = make_tx()
    tx.add_flag("refund")
    tx.add_flag("refund")
    assert tx.flags == ["refund"]


def test_display_title_fallbacks():
    assert make_tx(title="").display_title() == "某某面馆"
    assert make_tx(title="", counterparty="", platform_category="转账").display_title() == "转账"


def test_parse_result_round_trip():
    pr = ParseResult(
        source=SourceInfo(file="a.zip", platform="wechatpay", period=("2024-11-01", "2024-11-30")),
        transactions=[make_tx()],
        unknown_merchants=[UnknownMerchant("某店", ["x"], 1, Decimal("3"), "expense")],
        stats={"total": 1},
    )
    back = ParseResult.from_dict(pr.to_dict())
    assert back.transactions == pr.transactions
    assert back.unknown_merchants[0].total_amount == Decimal("3")
    assert back.source.period == ("2024-11-01", "2024-11-30")


def test_schema_file_in_sync():
    path = ROOT / "schema" / "transaction.schema.json"
    assert path.read_text(encoding="utf-8") == json_schema_text(), (
        "schema/transaction.schema.json is stale: run `b2n schema --json-schema > schema/transaction.schema.json`"
    )


def test_transaction_matches_schema_required_fields():
    schema = json_schema()["$defs"]["Transaction"]
    data = make_tx().to_dict()
    for name in schema["required"]:
        assert name in data
    assert set(data) <= set(schema["properties"])
