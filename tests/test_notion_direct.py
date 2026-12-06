import json
from datetime import datetime
from decimal import Decimal

import pytest

from bill2notion.adapters import get_adapter
from bill2notion.ingest import load_bill
from bill2notion.models import Transaction
from bill2notion.notion.client import NotionClient, NotionError, RateLimiter, page_values
from bill2notion.pipeline.clean import clean
from bill2notion.pipeline.normalize import CHINA_TZ
from bill2notion.sinks.notion_direct import BillsDataSource, DirectWriter, make_batch_id

from builders import write_wechat_xlsx

PERIOD = ("2026-11-05", "2026-12-05")


@pytest.fixture
def transactions(tmp_path):
    (table,) = load_bill(write_wechat_xlsx(tmp_path / "b.xlsx"))
    return clean(get_adapter(table.platform).parse(table.rows).transactions).kept


@pytest.fixture
def writer(client, bills_ds_id):
    return DirectWriter(BillsDataSource(client, bills_ds_id))


# --- retry / rate limit --------------------------------------------------------


def test_retry_after_is_honoured(fake):
    sleeps = []
    client = NotionClient(fake, rate=0, sleep=sleeps.append)
    fake.fail(NotionError(429, "rate_limited", "slow down", retry_after=7), path_prefix="users")
    assert client.me()["object"] == "user"
    assert sleeps == [7]


def test_5xx_and_network_errors_back_off_exponentially(fake):
    sleeps = []
    client = NotionClient(fake, rate=0, sleep=sleeps.append, backoff_base=1)
    fake.fail(NotionError(502, "bad_gateway", "x"), times=2)
    fake.fail(NotionError(None, "network_error", "reset"))
    client.me()
    assert len(sleeps) == 3
    assert 0.5 <= sleeps[0] <= 1 and 1 <= sleeps[1] <= 2 and 2 <= sleeps[2] <= 4


def test_gives_up_after_five_retries(fake):
    client = NotionClient(fake, rate=0, sleep=lambda s: None)
    fake.fail(NotionError(503, "service_unavailable", "x"), times=6)
    with pytest.raises(NotionError):
        client.me()
    assert fake.count("GET", "users/me") == 6


def test_4xx_is_not_retried(fake):
    client = NotionClient(fake, rate=0, sleep=lambda s: None)
    fake.fail(NotionError(400, "validation_error", "bad"))
    with pytest.raises(NotionError):
        client.me()
    assert fake.count("GET", "users/me") == 1


def test_rate_limiter_spaces_requests():
    now = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        now[0] += s

    limiter = RateLimiter(3.0, clock=lambda: now[0], sleep=sleep)
    for _ in range(4):
        limiter.acquire()
    assert sleeps == pytest.approx([1 / 3, 1 / 3, 1 / 3])


# --- writing ---------------------------------------------------------------------


def test_batch_id_format():
    assert (
        make_batch_id("wechatpay", datetime(2026, 12, 5, 20, 30, tzinfo=CHINA_TZ))
        == "2026-12-05T20:30 wechatpay"
    )


def test_write_creates_pages_with_all_fields(fake, writer, bills_ds_id, transactions):
    report = writer.write(transactions, batch="B1", period=PERIOD)
    assert report.created == len(transactions) and not report.failed
    rows = [page_values(p) for p in fake.rows(bills_ds_id)]
    kfc = next(r for r in rows if r["Transaction Number"] == "42000000000000000002")
    assert kfc["Price"] == 25.9
    assert kfc["Transaction Type"] == "支出"
    assert kfc["From"] == "WeChatPay"
    assert kfc["Date"] == "2026-11-06T12:00:00+08:00"
    assert kfc["Import Key"] == "wechatpay:42000000000000000002"
    assert kfc["Import Batch"] == "B1"
    refund = next(r for r in rows if r["Transaction Number"] == "50300000000000000004")
    assert refund["Flags"] == ["refund"] and refund["Linked"] == "wechatpay:42000000000000000003"


def test_write_is_idempotent(fake, writer, bills_ds_id, transactions):
    writer.write(transactions, batch="B1", period=PERIOD)
    second = writer.write(transactions, batch="B2", period=PERIOD)
    assert second.created == 0 and second.skipped_existing == len(transactions)
    assert len(fake.rows(bills_ds_id)) == len(transactions)


def test_failures_go_to_failed_jsonl_and_rerun_resumes(
    fake, writer, bills_ds_id, transactions, tmp_path
):
    failed_path = tmp_path / "out" / "failed.jsonl"
    fake.fail(
        NotionError(400, "validation_error", "boom"), method="POST", path_prefix="pages", times=2
    )
    first = writer.write(transactions, batch="B1", period=PERIOD, failed_path=failed_path)
    assert first.created == len(transactions) - 2
    assert len(first.failed) == 2
    lines = [json.loads(line) for line in failed_path.read_text(encoding="utf-8").splitlines()]
    assert {line["code"] for line in lines} == {"validation_error"}

    second = writer.write(transactions, batch="B1", period=PERIOD, failed_path=failed_path)
    assert second.created == 2 and not second.failed
    assert not failed_path.exists()
    assert len(fake.rows(bills_ds_id)) == len(transactions)


def test_status_change_updates_existing_row(fake, writer, bills_ds_id):
    pending = Transaction(
        "alipay",
        "9",
        "2026-11-10T10:00:00+08:00",
        "expense",
        Decimal("15"),
        title="收纳筐",
        status="等待确认收货",
        flags=["pending"],
    )
    writer.write([pending], batch="B1", period=PERIOD)
    done = Transaction(
        "alipay",
        "9",
        "2026-11-10T10:00:00+08:00",
        "expense",
        Decimal("15"),
        title="收纳筐",
        status="交易成功",
    )
    report = writer.write([done], batch="B2", period=PERIOD)
    assert report.updated == 1 and report.created == 0
    (row,) = [page_values(p) for p in fake.rows(bills_ds_id)]
    assert row["Status"] == "交易成功" and row["Flags"] == [] and row["Import Batch"] == "B1"


def test_legacy_rows_without_import_key_are_recognised(fake, client, bills_ds_id, writer):
    # A row written by the old version: no Import Key, only From + Transaction Number.
    client.create_page(
        bills_ds_id,
        {
            "Name": {"title": [{"text": {"content": "旧数据"}}]},
            "From": {"select": {"name": "WeChatPay"}},
            "Transaction Number": {"rich_text": [{"text": {"content": "777"}}]},
            "Date": {"date": {"start": "2026-11-10T10:00:00+08:00"}},
        },
    )
    tx = Transaction("wechatpay", "777", "2026-11-10T10:00:00+08:00", "expense", Decimal("1"))
    report = writer.write([tx], batch="B", period=PERIOD)
    assert report.created == 0 and report.skipped_existing == 1


def test_rollback_trashes_only_that_batch(fake, writer, bills_ds_id, transactions):
    writer.write(transactions[:3], batch="B1", period=PERIOD)
    writer.write(transactions[3:], batch="B2", period=PERIOD)
    preview = writer.rollback("B1", dry_run=True)
    assert preview["found"] == 3 and preview["trashed"] == 0
    result = writer.rollback("B1")
    assert result["trashed"] == 3
    assert len(fake.rows(bills_ds_id)) == len(transactions) - 3


def _row(fake, bills_ds_id):
    (row,) = [page_values(p) for p in fake.rows(bills_ds_id)]
    return row


def _set(client, fake, bills_ds_id, properties):
    (page,) = fake.rows(bills_ds_id)
    client.update_page(page["id"], properties=properties)


def _tx(status, flags=(), category=None):
    return Transaction(
        "alipay",
        "10",
        "2026-11-12T10:00:00+08:00",
        "expense",
        Decimal("30"),
        title="某某小店",
        counterparty="某某小店",
        status=status,
        flags=list(flags),
        category=category,
    )


def test_status_update_keeps_user_category_and_cleared_review(fake, client, writer, bills_ds_id):
    writer.write([_tx("等待确认收货", ["pending", "needs_review"])], batch="B1", period=PERIOD)
    # The user sets a category and removes needs_review in Notion.
    _set(
        client,
        fake,
        bills_ds_id,
        {
            "Category": {"select": {"name": "购物"}},
            "Flags": {"multi_select": [{"name": "pending"}]},
        },
    )
    # A later import still cannot classify the merchant, and the status changed.
    report = writer.write([_tx("交易成功", ["needs_review"])], batch="B2", period=PERIOD)
    assert report.updated == 1
    row = _row(fake, bills_ds_id)
    assert row["Status"] == "交易成功"
    assert row["Flags"] == [] and row["Category"] == "购物"


def test_status_update_keeps_review_the_user_left(fake, writer, bills_ds_id):
    writer.write([_tx("等待确认收货", ["pending", "needs_review"])], batch="B1", period=PERIOD)
    writer.write([_tx("交易成功", ["needs_review"])], batch="B2", period=PERIOD)
    assert _row(fake, bills_ds_id)["Flags"] == ["needs_review"]


def test_status_update_fills_category_of_unclassified_row(fake, client, writer, bills_ds_id):
    writer.write([_tx("等待确认收货", ["pending", "needs_review"])], batch="B1", period=PERIOD)
    # Meanwhile the user added a rule: the next import classifies the row.
    writer.write([_tx("交易成功", category="购物")], batch="B2", period=PERIOD)
    row = _row(fake, bills_ds_id)
    assert row["Category"] == "购物" and row["Flags"] == []
    # ...but a category the user chose is never overwritten.
    _set(client, fake, bills_ds_id, {"Category": {"select": {"name": "日用"}}})
    writer.write([_tx("已退款", category="购物")], batch="B3", period=PERIOD)
    assert _row(fake, bills_ds_id)["Category"] == "日用"
