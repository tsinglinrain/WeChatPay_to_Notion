import json
from decimal import Decimal

import pytest

from bill2notion.errors import B2NError
from bill2notion.models import Transaction
from bill2notion.pipeline.dedup import dedup, load_existing, parse_existing


def tx(txid, status="支付成功", platform="wechatpay"):
    return Transaction(
        platform=platform,
        transaction_id=txid,
        occurred_at="2026-11-05T08:00:00+08:00",
        direction="expense",
        amount=Decimal("1"),
        status=status,
    )


def test_new_and_duplicates():
    result = dedup([tx("1"), tx("2"), tx("3")], parse_existing(["wechatpay:2"]))
    assert [t.transaction_id for t in result.new] == ["1", "3"]
    assert result.duplicates == ["wechatpay:2"]


def test_idempotent_second_import():
    txs = [tx("1"), tx("2")]
    first = dedup(txs, {})
    existing = parse_existing([t.key for t in first.new])
    second = dedup(txs, existing)
    assert second.new == [] and len(second.duplicates) == 2


def test_same_key_twice_in_one_file():
    result = dedup([tx("1"), tx("1")], {})
    assert len(result.new) == 1
    assert result.in_file_duplicates == ["wechatpay:1"]


def test_status_change_detected():
    existing = parse_existing(
        [
            {
                "Import Key": "alipay:9",
                "Status": "等待确认收货",
                "url": "https://www.notion.so/abcdef0123456789abcdef0123456789",
            }
        ]
    )
    result = dedup([tx("9", "交易成功", "alipay")], existing)
    assert result.status_changed == ["alipay:9"]
    assert result.updates == {"alipay:9": "abcdef0123456789abcdef0123456789"}
    assert result.new == []


def test_unchanged_status_is_plain_duplicate():
    existing = parse_existing([{"key": "wechatpay:1", "status": "支付成功"}])
    result = dedup([tx("1")], existing)
    assert result.status_changed == [] and result.duplicates == ["wechatpay:1"]


@pytest.mark.parametrize(
    "data",
    [
        ["wechatpay:1"],
        {"keys": ["wechatpay:1"]},
        [{"Import Key": "wechatpay:1"}],
        {"results": [{"From": "WeChatPay", "Transaction Number": "1"}]},
        [{"properties": {"From": "WeChatPay", "Transaction Number": ["1"]}}],
    ],
)
def test_existing_formats(data):
    assert set(parse_existing(data)) == {"wechatpay:1"}


def test_load_existing_file(tmp_path):
    path = tmp_path / "existing_keys.json"
    path.write_text(json.dumps(["alipay:1"]), encoding="utf-8")
    assert "alipay:1" in load_existing(path)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(B2NError):
        load_existing(path)
