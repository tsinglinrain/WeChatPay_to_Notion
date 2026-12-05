from decimal import Decimal

import pytest

from bill2notion.adapters import get_adapter
from bill2notion.errors import B2NError
from bill2notion.ingest import load_bill
from bill2notion.pipeline.normalize import parse_amount, parse_datetime, parse_direction

from builders import (
    ALIPAY_CASES,
    WECHAT_CASES,
    alipay_csv_text,
    write_alipay_csv,
    write_encrypted_zip,
    write_wechat_xlsx,
)


def parse_file(path, password=None):
    (table,) = load_bill(path, password)
    return table.platform, get_adapter(table.platform).parse(table.rows)


# --- the two original example files --------------------------------------


def test_wechat_example_csv(fixtures_dir):
    platform, out = parse_file(fixtures_dir / "wechat_raw(example).csv")
    assert platform == "wechatpay"
    assert len(out.transactions) == 2
    first = out.transactions[0]
    assert first.transaction_id == "4200001700002303201406599120"  # trailing tab removed
    assert first.merchant_order_id == "20200000085313893125"
    assert first.amount == Decimal("100.00")
    assert first.occurred_at == "2023-03-20T08:53:26+08:00"
    assert first.direction == "expense"
    assert first.remarks == ""  # "/" becomes empty
    assert first.platform_category == "商户消费"
    assert first.key == "wechatpay:4200001700002303201406599120"
    # The header period "2023-02-31" is invalid, so it falls back to the data range.
    assert out.period == ("2023-03-20", "2023-04-11")


def test_alipay_example_csv_gbk(fixtures_dir):
    platform, out = parse_file(fixtures_dir / "alipay_raw(example).csv")
    assert platform == "alipay"
    assert len(out.transactions) == 10
    first = out.transactions[0]
    assert first.title == "379379"
    assert first.counterparty == "公寓"
    assert first.amount == Decimal("6.90")
    assert first.transaction_id == "20240820000035082066"
    assert first.platform_category == "日用百货"
    assert out.period == ("2024-08-13", "2024-08-22")
    assert not out.warnings


# --- synthetic case files ------------------------------------------------


def test_wechat_xlsx(tmp_path):
    path = write_wechat_xlsx(tmp_path / "微信支付账单流水文件(20261105-20261205).xlsx")
    platform, out = parse_file(path)
    assert platform == "wechatpay"
    assert len(out.transactions) == len(WECHAT_CASES)
    by_id = {t.transaction_id: t for t in out.transactions}
    assert by_id["42000000000000000002"].amount == Decimal("25.90")  # float cell
    assert by_id["45000000000000000005"].direction == "neutral"  # "/"
    assert by_id["45000000000000000005"].counterparty == ""
    assert by_id["10000500000000000008"].direction == "income"
    assert by_id["10000000000000000006"].merchant_order_id is None
    assert out.period == ("2026-11-05", "2026-12-05")


def test_alipay_cases(fixtures_dir):
    platform, out = parse_file(fixtures_dir / "alipay_cases.csv")
    assert platform == "alipay"
    assert len(out.transactions) == len(ALIPAY_CASES)
    refund = next(t for t in out.transactions if t.transaction_id.endswith("_R1"))
    assert refund.direction == "neutral"  # 不计收支 — cleaning turns it into income
    assert refund.merchant_order_id == "T200P0000000000004"


def test_wechat_csv_matches_xlsx(fixtures_dir):
    _, from_csv = parse_file(fixtures_dir / "wechat_cases.csv")
    _, from_xlsx = parse_file(fixtures_dir / "wechat_cases.xlsx")
    strip = lambda txs: [t.to_dict(include_raw=False) for t in txs]  # noqa: E731
    assert strip(from_csv.transactions) == strip(from_xlsx.transactions)


def test_platform_detected_by_content_not_name(tmp_path):
    path = write_alipay_csv(tmp_path / "微信支付账单.csv")  # misleading name
    platform, _ = parse_file(path)
    assert platform == "alipay"


def test_encrypted_zip(tmp_path):
    xlsx = write_wechat_xlsx(tmp_path / "bill.xlsx")
    zpath = write_encrypted_zip(
        tmp_path / "微信支付账单.zip",
        {"微信支付账单(20261105-20261205).xlsx": xlsx.read_bytes()},
        "123456",
    )
    platform, out = parse_file(zpath, "123456")
    assert platform == "wechatpay" and len(out.transactions) == len(WECHAT_CASES)

    with pytest.raises(B2NError) as err:
        load_bill(zpath, "000000")
    assert err.value.code == "bad_password"
    with pytest.raises(B2NError) as err:
        load_bill(zpath)
    assert err.value.code == "password_required"


def test_zip_with_two_platforms(tmp_path):
    xlsx = write_wechat_xlsx(tmp_path / "bill.xlsx")
    zpath = write_encrypted_zip(
        tmp_path / "bills.zip",
        {"a.xlsx": xlsx.read_bytes(), "b.csv": alipay_csv_text().encode("gbk")},
        "123456",
    )
    tables = load_bill(zpath, "123456")
    assert sorted(t.platform for t in tables) == ["alipay", "wechatpay"]


def test_bad_rows_become_warnings(tmp_path):
    cases = list(ALIPAY_CASES[:2]) + [
        (
            "2024-08-23 10:00:00",
            "其他",
            "x",
            "/",
            "y",
            "支出",
            "abc",
            "余额宝",
            "交易成功",
            "2024999",
            "",
            "",
            None,
        ),
        (
            "2024-08-23 10:00:00",
            "其他",
            "x",
            "/",
            "y",
            "支出",
            "1.00",
            "余额宝",
            "交易成功",
            "",
            "",
            "",
            None,
        ),
    ]
    path = write_alipay_csv(tmp_path / "a.csv", cases)
    _, out = parse_file(path)
    assert len(out.transactions) == 2
    assert len(out.warnings) == 2
    assert all("已跳过" in w for w in out.warnings)


def test_unknown_file_is_rejected(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(B2NError) as err:
        load_bill(path)
    assert err.value.code == "unknown_platform"


# --- normalize -------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("¥1,234.5", "1234.50"),
        ("￥8.00", "8.00"),
        ("6.9", "6.90"),
        (" 100 ", "100.00"),
        ("-3.10", "3.10"),
    ],
)
def test_parse_amount(text, expected):
    assert str(parse_amount(text)) == expected


def test_parse_amount_rejects_garbage():
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_parse_datetime_offset():
    assert parse_datetime("2024-08-13 12:34:56") == "2024-08-13T12:34:56+08:00"
    assert parse_datetime("2024/08/13 12:34") == "2024-08-13T12:34:00+08:00"


def test_parse_direction():
    assert parse_direction("支出") == "expense"
    assert parse_direction("收入") == "income"
    assert parse_direction("不计收支") == "neutral"
    assert parse_direction("/") == "neutral"
