import json

import pytest

from bill2notion import cli
from bill2notion.notion import connect as connect_mod
from bill2notion.notion.client import NotionError
from bill2notion.notion.connect import ModeDecision

from builders import write_wechat_xlsx


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr().out
    return code, (json.loads(out) if out.strip().startswith("{") else out)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("B2N_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    monkeypatch.delenv("NOTION_DATA_SOURCE_ID", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def direct(monkeypatch, client):
    monkeypatch.setenv("NOTION_TOKEN", "secret_test")
    monkeypatch.setattr(connect_mod, "connect", lambda: client)
    monkeypatch.setattr(
        connect_mod,
        "detect_mode",
        lambda requested=None, **kw: ModeDecision(requested or "direct", "test", True, True),
    )
    return client


@pytest.fixture
def bill(tmp_path):
    return str(write_wechat_xlsx(tmp_path / "微信支付账单.xlsx"))


def test_error_contract_for_missing_file(capsys):
    code, out = run(capsys, "parse", "nope.zip", "--mode", "mcp")
    assert code == 2
    assert out["error"]["code"] == "file_not_found"
    assert set(out["error"]) == {"code", "message", "hint"}


def test_json_schema_export(capsys):
    code, out = run(capsys, "schema", "--json-schema")
    assert code == 0 and out["title"] == "Bill2Notion ParseResult"


def test_parse_mcp_mode_with_existing(capsys, tmp_path, bill):
    existing = tmp_path / "existing_keys.json"
    existing.write_text(json.dumps(["wechatpay:42000000000000000002"]), encoding="utf-8")
    code, out = run(
        capsys, "parse", bill, "--mode", "mcp", "--existing", str(existing), "--out", "out"
    )
    assert code == 0
    assert out["stats"]["duplicate"] == 1
    assert out["stats"]["skipped"] == 1  # closed
    assert "transactions" not in out  # never dump the whole bill into the agent's context
    assert (tmp_path / "out" / "parse_result.json").exists()
    assert out["mode"] == "mcp"


def test_parse_without_existing_warns(capsys, bill):
    _, out = run(capsys, "parse", bill, "--mode", "mcp")
    assert any("未去重" in w for w in out["warnings"])


def test_direct_flow_init_parse_push_rollback(capsys, fake, direct, bill, tmp_path):
    parent = fake.add_parent_page()
    code, out = run(capsys, "init", "--parent", parent)
    assert code == 0 and out["databases"]["bills"]["created"]
    assert "bills_data_source_id" in (tmp_path / "config.toml").read_text(encoding="utf-8")
    bills_ds = out["databases"]["bills"]["data_source_id"]

    code, out = run(capsys, "doctor")
    assert out["mode"] == "direct" and out["databases"]["bills"]["data_source_id"] == bills_ds

    code, out = run(capsys, "parse", bill, "--out", "out")
    assert code == 0 and out["stats"]["new"] == 12 and out["stats"]["duplicate"] == 0

    code, out = run(capsys, "push", "out", "--batch", "B1")
    assert code == 0 and out["push"]["created"] == 12
    assert len(fake.rows(bills_ds)) == 12

    # Importing the same bill again changes nothing.
    code, out = run(capsys, "parse", bill, "--out", "out2")
    assert out["stats"]["new"] == 0 and out["stats"]["duplicate"] == 12
    code, out = run(capsys, "push", "out2")
    assert out["push"]["created"] == 0
    assert len(fake.rows(bills_ds)) == 12

    code, out = run(capsys, "rollback", "--batch", "B1")
    assert out["trashed"] == 12 and fake.rows(bills_ds) == []


def test_push_partial_failure_exit_code(capsys, fake, direct, bill, tmp_path):
    run(capsys, "init", "--parent", fake.add_parent_page())
    run(capsys, "parse", bill, "--out", "out")
    fake.fail(NotionError(400, "validation_error", "bad"), method="POST", path_prefix="pages")
    code, out = run(capsys, "push", "out")
    assert code == cli.EXIT_PARTIAL
    assert out["push"]["failed"] == 1 and (tmp_path / "out" / "failed.jsonl").exists()
    code, out = run(capsys, "push", "out")  # resume
    assert code == 0 and out["push"]["created"] == 1


def test_parse_direct_without_database(capsys, direct, bill):
    code, out = run(capsys, "parse", bill)
    assert code == 2 and out["error"]["code"] == "no_database"


def test_rollback_mcp_gives_instructions(capsys):
    code, out = run(capsys, "rollback", "--batch", "B1", "--mode", "mcp")
    assert code == 0 and out["mode"] == "mcp" and "Import Batch" in out["instructions"]


def test_human_output(capsys, bill):
    code, out = run(capsys, "parse", bill, "--mode", "mcp", "--human")
    assert code == 0 and "stats:" in out


def test_token_never_printed(capsys, fake, direct, bill):
    run(capsys, "init", "--parent", fake.add_parent_page())
    for argv in (("doctor",), ("parse", bill, "--out", "out"), ("push", "out")):
        cli.main(list(argv))
        assert "secret_test" not in capsys.readouterr().out


def test_import_is_parse_plus_push(capsys, fake, direct, bill):
    out = run(capsys, "init", "--parent", fake.add_parent_page())[1]
    bills_ds = out["databases"]["bills"]["data_source_id"]
    code, out = run(capsys, "import", bill, "--out", "imp")
    assert code == 0 and out["push"]["created"] == 12
    assert out["stats"]["needs_review"] > 0  # no model in CLI import: unknown merchants flagged
    code, out = run(capsys, "import", bill, "--out", "imp")
    assert out["push"]["created"] == 0 and len(fake.rows(bills_ds)) == 12


def test_push_reuses_parse_batch_for_resume(capsys, fake, direct, bill):
    run(capsys, "init", "--parent", fake.add_parent_page())
    _, parsed = run(capsys, "parse", bill, "--out", "out")
    fake.fail(NotionError(400, "validation_error", "bad"), method="POST", path_prefix="pages")
    _, first = run(capsys, "push", "out")
    _, second = run(capsys, "push", "out")
    assert first["import_batch"] == second["import_batch"] == parsed["import_batch"]
    _, out = run(capsys, "rollback", "--batch", parsed["import_batch"])
    assert out["trashed"] == 12
