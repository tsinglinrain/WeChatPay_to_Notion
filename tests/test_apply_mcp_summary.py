import json
from decimal import Decimal

import pytest

from bill2notion import cli
from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.models import ParseResult, SourceInfo, Transaction
from bill2notion.pipeline.apply import apply_classifications, parse_classifications
from bill2notion.pipeline.classify import unknown_merchants
from bill2notion.pipeline.summary import summarize
from bill2notion.sinks.mcp_payload import MAX_PAGES_PER_CALL, page_properties, write_page_batches

from builders import write_wechat_xlsx

CATS = Categories.preset()


def tx(counterparty, txid, direction="expense", amount="10", **kw):
    return Transaction(
        "wechatpay",
        txid,
        "2026-11-05T08:00:00+08:00",
        direction,
        Decimal(amount),
        title="商品",
        counterparty=counterparty,
        **kw,
    )


def result_with(*txs):
    result = ParseResult(source=SourceInfo("bill.xlsx", "wechatpay"), transactions=list(txs))
    result.unknown_merchants = unknown_merchants(result.transactions)
    return result


# ---- apply -------------------------------------------------------------------


def test_apply_sets_category_and_rule():
    result = result_with(tx("某面馆", "1"), tx("某面馆", "2"), tx("某书店", "3"))
    items = parse_classifications(
        [
            {
                "counterparty": "某面馆",
                "merchant": "面馆",
                "category": "餐饮",
                "confidence": 0.95,
                "save_rule": True,
            }
        ]
    )
    report = apply_classifications(result, items, CATS)
    a, b, c = result.transactions
    assert (a.category, a.merchant, a.classified_by) == ("餐饮", "面馆", "model")
    assert b.category == "餐饮"
    assert c.category is None and c.has_flag("needs_review")  # not classified by the model
    assert report.rows_classified == 2 and report.not_classified == ["某书店"]
    (rule,) = report.new_rules
    assert (rule.pattern, rule.match, rule.field, rule.source) == (
        "某面馆",
        "exact",
        "counterparty",
        "agent",
    )
    assert result.unknown_merchants == []


def test_unknown_category_rejects_whole_file():
    result = result_with(tx("某面馆", "1"))
    items = parse_classifications(
        [{"counterparty": "某面馆", "category": "宵夜", "confidence": 0.9}]
    )
    with pytest.raises(B2NError) as err:
        apply_classifications(result, items, CATS)
    assert err.value.code == "invalid_classifications" and "宵夜" in err.value.message
    assert result.transactions[0].category is None  # nothing applied


def test_low_confidence_needs_review_and_no_rule():
    result = result_with(tx("某店", "1"))
    items = parse_classifications(
        [{"counterparty": "某店", "category": "购物", "confidence": 0.4, "save_rule": True}]
    )
    report = apply_classifications(result, items, CATS)
    t = result.transactions[0]
    assert t.category is None and t.has_flag("needs_review")
    assert report.low_confidence == ["某店"] and report.new_rules == []


def test_direction_mismatch_is_flagged():
    result = result_with(tx("某公司", "1", direction="income"))
    items = parse_classifications(
        [{"counterparty": "某公司", "category": "餐饮", "confidence": 0.9}]
    )
    report = apply_classifications(result, items, CATS)
    assert result.transactions[0].category is None and report.direction_mismatch == ["某公司"]


def test_bad_regex_rule_rejected():
    result = result_with(tx("某店", "1"))
    items = parse_classifications(
        [
            {
                "counterparty": "某店",
                "category": "购物",
                "save_rule": True,
                "rule": {"pattern": "([", "match": "正则"},
            }
        ]
    )
    with pytest.raises(B2NError):
        apply_classifications(result, items, CATS)


def test_malformed_classifications():
    with pytest.raises(B2NError):
        parse_classifications("nope")
    with pytest.raises(B2NError):
        parse_classifications([{"category": "餐饮"}])
    assert parse_classifications({"classifications": []}) == []


# ---- MCP payload -----------------------------------------------------------


def test_page_properties_flat_format():
    t = tx(
        "某面馆", "42", merchant="面馆", category="餐饮", payment_method="零钱", status="支付成功"
    )
    t.flags = ["refunded"]
    props = page_properties(t, batch="B1")
    assert props["date:Date:start"] == "2026-11-05T08:00:00+08:00"
    assert props["date:Date:is_datetime"] == 1
    assert props["Price"] == 10.0 and isinstance(props["Price"], float)
    assert props["Transaction Type"] == "支出" and props["From"] == "WeChatPay"
    assert props["Flags"] == ["refunded"]
    assert props["Import Key"] == "wechatpay:42" and props["Import Batch"] == "B1"
    assert "Remarks" not in props  # empty text is omitted
    assert json.loads(page_properties(t, multi_select="json")["Flags"]) == ["refunded"]


def test_batches_of_100(tmp_path):
    result = result_with(*[tx(f"店{i}", str(i)) for i in range(205)])
    files = write_page_batches(
        tmp_path, result, {"bills_data_source_id": "ds-1", "import_batch": "B"}
    )
    assert len(files["pages"]) == 3 and files["rules_pages"] == []
    first = json.loads((tmp_path / "pages_001.json").read_text(encoding="utf-8"))
    assert first["tool"] == "notion-create-pages" and first["batches"] == 3
    assert first["arguments"]["parent"] == {"type": "data_source_id", "data_source_id": "ds-1"}
    assert len(first["arguments"]["pages"]) == MAX_PAGES_PER_CALL
    last = json.loads((tmp_path / "pages_003.json").read_text(encoding="utf-8"))
    assert last["count"] == 5
    # rewriting with fewer rows removes stale batches
    write_page_batches(tmp_path, result_with(tx("a", "1")), {"bills_data_source_id": "ds-1"})
    assert not (tmp_path / "pages_002.json").exists()


def test_missing_data_source_id_warns(tmp_path):
    files = write_page_batches(tmp_path, result_with(tx("a", "1")), {})
    assert "warning" in files


# ---- summary -----------------------------------------------------------------


def test_summary_totals():
    refund = tx("某店", "2", direction="income", amount="3", category="退款")
    refund.flags = ["refund"]
    result = result_with(
        tx("某店", "1", amount="10.5", category="购物"),
        tx("某面馆", "3", amount="20", category="餐饮"),
        refund,
    )
    s = summarize(result, {"created": 3})
    assert s["totals"] == {
        "expense": "30.50",
        "income": "3.00",
        "refunds": "3.00",
        "net_expense": "27.50",
    }
    assert s["expense_by_category"][0] == {"category": "餐饮", "amount": "20.00", "count": 1}
    assert s["push"] == {"created": 3}


# ---- CLI, MCP mode end to end ----------------------------------------------


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("B2N_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_DATA_SOURCE_ID", raising=False)
    monkeypatch.chdir(tmp_path)


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_mcp_flow_parse_apply_summary(capsys, tmp_path):
    bill = str(write_wechat_xlsx(tmp_path / "微信支付账单.xlsx"))
    code, out = run(
        capsys,
        "parse",
        bill,
        "--mode",
        "mcp",
        "--data-source-id",
        "ds-1",
        "--rules-data-source-id",
        "ds-r",
    )
    assert code == 0 and out["stats"]["unknown_merchants"] == 1
    unknown = json.loads((tmp_path / "out" / "unknown_merchants.json").read_text(encoding="utf-8"))
    name = unknown[0]["counterparty"]

    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps([{"counterparty": name, "category": "不存在的分类"}], ensure_ascii=False),
        encoding="utf-8",
    )
    code, out = run(capsys, "apply", "--classifications", str(bad))
    assert code != 0 and out["error"]["code"] == "invalid_classifications"

    good = tmp_path / "classifications.json"
    good.write_text(
        json.dumps(
            [{"counterparty": name, "category": "购物", "confidence": 0.9, "save_rule": True}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    for _ in range(2):  # apply is idempotent
        code, out = run(capsys, "apply", "--classifications", str(good))
        assert code == 0 and out["apply"]["rows_classified"] == 1
    assert out["stats"]["classified_by_model"] == 1 and out["stats"]["unknown_merchants"] == 0
    rules = json.loads((tmp_path / "out" / "rules_pages_001.json").read_text(encoding="utf-8"))
    assert rules["arguments"]["parent"]["data_source_id"] == "ds-r"
    assert rules["arguments"]["pages"][0]["properties"]["Source"] == "agent"
    pages = json.loads((tmp_path / "out" / "pages_001.json").read_text(encoding="utf-8"))
    cats = [p["properties"].get("Category") for p in pages["arguments"]["pages"]]
    assert "购物" in cats

    code, out = run(capsys, "summary")
    assert code == 0 and out["rows"]["new"] == pages["count"]


# ---- MCP queries -------------------------------------------------------------


def test_date_windows_respect_limit():
    from datetime import date

    from bill2notion.sinks.mcp_queries import date_windows

    days = [date(2026, 11, d) for d in range(1, 11) for _ in range(30)]  # 300 rows, 30/day
    windows = date_windows(days, max_rows=80)
    assert windows[0] == (date(2026, 11, 1), date(2026, 11, 2))
    assert len(windows) == 5 and windows[-1][1] == date(2026, 11, 10)


def test_queries_then_parse_with_multiple_existing_files(capsys, tmp_path):
    bill = str(write_wechat_xlsx(tmp_path / "微信支付账单.xlsx"))
    code, out = run(
        capsys, "queries", bill, "--data-source-id", "ds-1", "--rules-data-source-id", "ds-r"
    )
    assert code == 0
    (query,) = out["existing_queries"]
    data = query["arguments"]["data"]
    assert data["mode"] == "rows" and data["data_source_url"] == "collection://ds-1"
    platform_filter, date_filter = data["filter"]["filters"]
    assert platform_filter["value"]["value"] == "WeChatPay"
    assert date_filter["value"]["value"]["start_date"] == "2026-11-04"  # one-day margin
    assert out["rules_query"]["arguments"]["data"]["data_source_url"] == "collection://ds-r"

    # the agent saves each response; responses are merged
    (tmp_path / "existing_001.json").write_text(
        json.dumps(
            {"results": [{"Import Key": "wechatpay:42000000000000000002", "Status": "支付成功"}]}
        ),
        encoding="utf-8",
    )
    (tmp_path / "existing_002.json").write_text(
        json.dumps(["wechatpay:53110000000000000001"]), encoding="utf-8"
    )
    code, out = run(capsys, "parse", bill, "--mode", "mcp", "--existing", "existing_*.json")
    assert code == 0 and out["stats"]["duplicate"] == 2


def test_queries_requires_data_source(capsys, tmp_path):
    bill = str(write_wechat_xlsx(tmp_path / "w.xlsx"))
    code, out = run(capsys, "queries", bill)
    assert code == 2 and out["error"]["code"] == "no_database"
