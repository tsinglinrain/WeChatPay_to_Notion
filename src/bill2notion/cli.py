"""``b2n`` — the command line used by people, cron jobs and agents alike.

Every sub-command prints exactly one JSON object on stdout (``--human`` for a
readable rendering). Errors print ``{"error": {"code", "message", "hint"}}``
and exit non-zero. Logs go to stderr. Tokens and zip passwords are never
printed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import platform
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from bill2notion import __version__
from bill2notion.config import Config, load_config, load_dotenv
from bill2notion.errors import B2NError
from bill2notion.models import json_schema, json_schema_text
from bill2notion.notion.client import NotionError
from bill2notion.pipeline.normalize import CHINA_TZ

log = logging.getLogger("bill2notion")

EXIT_PARTIAL = 3  # push finished but some rows failed (see failed.jsonl)


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------


def _to_jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    raise TypeError(type(value).__name__)


def emit(data: Any, human: bool = False) -> None:
    if human:
        import yaml

        text = yaml.safe_dump(
            json.loads(json.dumps(data, default=_to_jsonable, ensure_ascii=False)),
            allow_unicode=True,
            sort_keys=False,
        )
        sys.stdout.write(text)
    else:
        sys.stdout.write(
            json.dumps(data, default=_to_jsonable, ensure_ascii=False, indent=2) + "\n"
        )
    sys.stdout.flush()


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(ValueError, OSError):
                stream.reconfigure(encoding="utf-8")


def _setup_logging(verbose: int) -> None:
    level = logging.WARNING if verbose == 0 else logging.INFO if verbose == 1 else logging.DEBUG
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("bill2notion")
    root.handlers[:] = [handler]
    root.setLevel(level)
    root.propagate = False


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------


def _config(args: argparse.Namespace) -> Config:
    return load_config(getattr(args, "config", None))


def _mode(args: argparse.Namespace):
    from bill2notion.notion.connect import detect_mode

    return detect_mode(getattr(args, "mode", None))


def _bills(client, config: Config, data_source_id: str | None = None):
    from bill2notion.notion.connect import field_map, resolve_databases
    from bill2notion.sinks.notion_direct import BillsDataSource

    refs = resolve_databases(client, config) if not data_source_id else None
    ds_id = data_source_id or (refs["bills"].data_source_id if refs and refs["bills"] else None)
    if not ds_id:
        raise B2NError(
            "no_database",
            "没有找到 Bill2Notion 账单库",
            "运行 b2n init --parent <Notion 页面链接> 新建，或 b2n init --adopt <旧数据库链接> 纳管",
            exit_code=2,
        )
    rules_id = (
        refs["rules"].data_source_id if refs and refs.get("rules") else config.rules_data_source_id
    )
    return BillsDataSource(client, ds_id, field_map(config)), rules_id


def _out_dir(args: argparse.Namespace) -> Path:
    return Path(getattr(args, "out", None) or getattr(args, "dir", None) or "out")


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> dict:
    from bill2notion.notion.connect import resolve_databases

    deps = {}
    for module in ("pyzipper", "openpyxl", "yaml", "notion_client"):
        try:
            __import__(module)
            deps[module] = True
        except ImportError:
            deps[module] = False
    decision = _mode(args)
    config = _config(args)
    report: dict[str, Any] = {
        "version": __version__,
        "python": platform.python_version(),
        "python_ok": sys.version_info >= (3, 10),
        "dependencies": deps,
        **decision.to_dict(),
        "config_path": str(config.path),
        "config_exists": config.path.exists(),
        "databases": {"bills": None, "rules": None},
    }
    next_steps: list[str] = []
    if decision.mode == "direct":
        from bill2notion.notion.connect import connect

        refs = resolve_databases(connect(), config)
        report["databases"] = {role: ref.to_dict() if ref else None for role, ref in refs.items()}
        if not refs["bills"]:
            next_steps.append("b2n init --parent <Notion 页面链接>（或 --adopt <旧账单库链接>）")
        next_steps.append("b2n parse <账单文件> --password <解压密码> --out out/")
    else:
        next_steps += [
            "用 Notion MCP 查找标题为“Bill2Notion · 账单”“Bill2Notion · 商户规则”的数据库；没有则运行 b2n schema --ddl 并用 notion-create-database 建库",
            "b2n queries <账单文件> --password <解压密码> --data-source-id <账单库 id> --rules-data-source-id <规则库 id>：逐个执行输出的查询并按 save_as 保存结果",
            "b2n parse <账单文件> --password <解压密码> --existing existing_*.json --rules rules.json --data-source-id <账单库 id> --rules-data-source-id <规则库 id> --out out/",
        ]
    report["next_steps"] = next_steps
    return report


def cmd_init(args: argparse.Namespace) -> dict:
    from bill2notion.notion.connect import base_categories, connect, field_map
    from bill2notion.notion.init import adopt_database, find_managed, init_databases

    config = _config(args)
    client = connect()
    categories = base_categories(config, args.categories)
    if args.adopt:
        outcome = adopt_database(
            client,
            args.adopt,
            categories=categories,
            field_map=field_map(config),
            parent=args.parent,
            backfill=not args.no_backfill,
        )
        refs = {"bills": outcome["bills"], "rules": outcome["rules"]}
        legacy = outcome["legacy_category_options"]
        if legacy:
            ignore = list(dict.fromkeys((config.categories.get("ignore") or []) + legacy))
            config.categories["ignore"] = ignore
        extra = {"backfill": outcome["backfill"], "ignored_legacy_categories": legacy}
    elif args.parent:
        refs = init_databases(client, args.parent, categories, field_map(config))
        extra = {}
    else:
        refs = {role: find_managed(client, role) for role in ("bills", "rules")}
        if not refs["bills"]:
            raise B2NError(
                "missing_argument",
                "首次使用需要指定放数据库的 Notion 页面",
                "b2n init --parent <页面链接>；该页面需先在 ··· → Connections 中添加你的集成",
                exit_code=2,
            )
        extra = {}

    for role, ref in refs.items():
        if ref:
            config.notion[f"{role}_database_id"] = ref.database_id
            config.notion[f"{role}_data_source_id"] = ref.data_source_id
    saved = None
    if not args.no_save:
        saved = str(config.save())
    return {
        "databases": {r: ref.to_dict() if ref else None for r, ref in refs.items()},
        "config_saved": saved,
        **extra,
    }


def cmd_schema(args: argparse.Namespace) -> Any:
    from bill2notion.notion.connect import base_categories
    from bill2notion.notion.schema import ddl_bundle

    if args.json_schema:
        if args.human:
            return json_schema()
        sys.stdout.write(json_schema_text())
        return None
    return {
        "databases": ddl_bundle(base_categories(_config(args), args.categories)),
        "instructions": (
            "对每一项调用官方 Notion MCP 的 notion-create-database：parent 为用户指定的页面，"
            "title / description / schema 原样传入；description 中的 bill2notion 标记用于之后重新找到数据库，不要删改。"
            "记下返回的 data source id（collection://…）。"
        ),
    }


def _load_rules_option(path: str | None):
    from bill2notion.pipeline.classify import load_rules_file

    if not path:
        return [], None
    try:
        return load_rules_file(path)
    except FileNotFoundError:
        raise B2NError(
            "file_not_found", f"找不到规则文件：{Path(path).name}", exit_code=2
        ) from None
    except ValueError as exc:
        raise B2NError("bad_rules_file", f"规则文件有误：{exc}") from exc


def cmd_parse(args: argparse.Namespace) -> dict:
    from bill2notion.notion.connect import base_categories, categories_from_options
    from bill2notion.pipeline.classify import RuleSet
    from bill2notion.pipeline.dedup import load_existing
    from bill2notion.pipeline.run import ParseOptions, parse_bill
    from bill2notion.sinks.notion_direct import make_batch_id
    from bill2notion.workspace import NEW_RULES, save_base, save_result

    config = _config(args)
    out_dir = _out_dir(args)
    password = args.password or os.environ.get("B2N_ZIP_PASSWORD") or None
    decision = _mode(args)
    categories = base_categories(config, args.categories)
    extra_rules, file_categories = _load_rules_option(args.rules)
    if file_categories and not args.categories:
        categories = categories.restricted_to(file_categories)

    existing = load_existing(args.existing) if args.existing else None
    bills_ds_id = args.data_source_id
    rules_ds_id = None
    if decision.mode == "direct":
        from bill2notion.notion.connect import connect
        from bill2notion.notion.rules_db import read_rules

        bills, rules_ds_id = _bills(connect(), config, args.data_source_id)
        bills_ds_id = bills.id
        if not args.categories:
            categories = categories_from_options(
                categories, bills.select_options("category"), config
            )
        if rules_ds_id and not args.rules:
            extra_rules = read_rules(bills.client, rules_ds_id)
        if existing is None:
            existing = bills.existing_rows

    options = ParseOptions(
        password=password,
        existing=existing,
        rules=RuleSet.builtin().with_rules(extra_rules),
        categories=categories,
        mark_unclassified=args.no_model,
    )
    result = parse_bill(args.file, options)
    meta = {
        "mode": decision.mode,
        "mode_reason": decision.reason,
        "bills_data_source_id": bills_ds_id,
        "rules_data_source_id": rules_ds_id or args.rules_data_source_id,
        "categories": categories.by_kind(),
        "parsed_at": datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
    }
    meta["import_batch"] = make_batch_id(result.source.platform)
    meta["fields"] = dict(config.fields)
    meta["mcp_multi_select"] = args.mcp_multi_select
    (out_dir / NEW_RULES).unlink(missing_ok=True)
    files = save_result(out_dir, result, meta)
    files["base"] = save_base(out_dir, result)
    files.update(_write_handoff(out_dir, result, meta))
    summary = result.to_dict(include_transactions=False)
    summary["mode"] = decision.mode
    summary["import_batch"] = meta["import_batch"]
    summary["files"] = files
    summary["next"] = _next_after_parse(result, decision.mode, out_dir)
    return summary


def _write_handoff(out_dir: Path, result, meta: dict) -> dict[str, Any]:
    """MCP mode: (re)write pages_NNN.json / rules_pages_NNN.json for the agent."""
    from bill2notion.sinks.mcp_payload import write_page_batches

    if meta.get("mode") != "mcp":
        return {}
    return write_page_batches(out_dir, result, meta)


def _next_after_parse(result, mode: str, out_dir: Path) -> list[str]:
    steps = []
    if result.unknown_merchants:
        steps.append(
            f"为 unknown_merchants 中的 {len(result.unknown_merchants)} 个商户分类，写 classifications.json，"
            f"再运行 b2n apply --classifications classifications.json --out {out_dir}"
        )
    if mode == "direct":
        steps.append(f"b2n push {out_dir}")
    else:
        steps.append(f"把 {out_dir}/pages_NNN.json 逐个原样交给 Notion MCP 的 notion-create-pages")
    steps.append(f"b2n summary {out_dir}")
    return steps


def _categories_from_meta(meta: dict, config: Config):
    from bill2notion.categories import Categories
    from bill2notion.notion.connect import base_categories

    if meta.get("categories"):
        return Categories.from_by_kind(meta["categories"])
    return base_categories(config)


def cmd_apply(args: argparse.Namespace) -> dict:
    from bill2notion.pipeline.apply import apply_classifications, parse_classifications
    from bill2notion.pipeline.clean import CleaningRules
    from bill2notion.pipeline.run import compute_stats
    from bill2notion.workspace import (
        NEW_RULES,
        PARSE_RESULT,
        UNKNOWN,
        load_result,
        read_json,
        write_json,
    )

    out_dir = _out_dir(args)
    result, meta = load_result(out_dir, base=True)
    categories = _categories_from_meta(meta, _config(args))
    items = parse_classifications(read_json(Path(args.classifications)))
    report = apply_classifications(
        result, items, categories, CleaningRules.builtin().model_excluded_flags
    )
    result.stats = compute_stats(result, result.stats.get("total", len(result.transactions)))
    write_json(out_dir / PARSE_RESULT, result.to_dict())
    write_json(out_dir / UNKNOWN, [m.to_dict() for m in result.unknown_merchants])
    write_json(out_dir / NEW_RULES, [r.to_dict() for r in report.new_rules])
    files = _write_handoff(out_dir, result, meta)
    output = {"apply": report.to_dict(), "stats": result.stats, "files": files}
    if meta.get("mode") == "direct":
        output["next"] = [f"b2n push {out_dir}", f"b2n summary {out_dir}"]
    else:
        output["next"] = [
            f"把 {out_dir}/pages_NNN.json 的 arguments 逐个原样交给 notion-create-pages",
            f"把 {out_dir}/rules_pages_NNN.json（如有）交给 notion-create-pages 写入商户规则库",
            f"b2n summary {out_dir}",
        ]
    return output


def cmd_summary(args: argparse.Namespace) -> dict:
    from bill2notion.pipeline.summary import summarize
    from bill2notion.workspace import PUSH_RESULT, load_result, read_json

    out_dir = _out_dir(args)
    result, _ = load_result(out_dir)
    push_path = out_dir / PUSH_RESULT
    return summarize(result, read_json(push_path) if push_path.exists() else None)


def cmd_queries(args: argparse.Namespace) -> dict:
    """MCP mode: the notion-query-data-sources calls needed before parse."""
    from bill2notion.notion.connect import field_map
    from bill2notion.pipeline.run import ParseOptions, parse_bill
    from bill2notion.sinks.mcp_queries import existing_queries, rules_query
    from bill2notion.workspace import write_json

    config = _config(args)
    password = args.password or os.environ.get("B2N_ZIP_PASSWORD") or None
    bills_ds = args.data_source_id or config.bills_data_source_id
    if not bills_ds:
        raise B2NError(
            "no_database",
            "需要账单库的 data source id",
            "用 Notion MCP 找到“Bill2Notion · 账单”，用 --data-source-id 传入（collection://… 也可以）",
            exit_code=2,
        )
    result = parse_bill(args.file, ParseOptions(password=password, existing={}))
    output: dict[str, Any] = {
        "source": result.source.to_dict(),
        "rows": len(result.transactions),
        "existing_queries": existing_queries(
            result.transactions, result.source.platform, bills_ds, field_map(config), args.max_rows
        ),
    }
    rules_ds = args.rules_data_source_id or config.rules_data_source_id
    if rules_ds:
        output["rules_query"] = rules_query(rules_ds)
    output["instructions"] = [
        "逐个调用 notion-query-data-sources，arguments 原样传入，把每次的返回结果按 save_as 保存为 JSON 文件",
        "如果某次正好返回 100 行，说明窗口内可能还有更多：用 --max-rows 40 重新运行 b2n queries",
        "b2n parse <账单文件> --existing existing_*.json"
        + (" --rules rules.json" if rules_ds else "")
        + f" --data-source-id {bills_ds} --out out/",
    ]
    out_dir = _out_dir(args)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "queries.json", output)
    return output


def cmd_push(args: argparse.Namespace) -> tuple[dict, int]:
    from bill2notion.notion.connect import connect
    from bill2notion.sinks.notion_direct import DirectWriter, make_batch_id
    from bill2notion.workspace import FAILED, PUSH_RESULT, load_result, write_json

    out_dir = _out_dir(args)
    result, meta = load_result(out_dir)
    config = _config(args)
    client = connect()
    bills, rules_ds_id = _bills(
        client, config, args.data_source_id or meta.get("bills_data_source_id")
    )
    batch = args.batch or meta.get("import_batch") or make_batch_id(result.source.platform)
    report = DirectWriter(bills, concurrency=args.concurrency).write(
        result.transactions,
        batch=batch,
        updates=result.updates,
        period=result.source.period,
        failed_path=out_dir / FAILED,
    )
    output: dict[str, Any] = {"push": report.to_dict(), "import_batch": batch}
    rules_ds_id = rules_ds_id or meta.get("rules_data_source_id")
    if rules_ds_id:
        from bill2notion.notion.rules_db import push_rules

        output["rules"] = push_rules(client, rules_ds_id, out_dir, result)
    write_json(out_dir / PUSH_RESULT, output)
    if report.failed:
        output["hint"] = (
            f"{len(report.failed)} 行写入失败，详见 {out_dir / FAILED}；修复后重新运行同一命令即可续传（已写入的行不会重复）"
        )
        return output, EXIT_PARTIAL
    return output, 0


def cmd_rollback(args: argparse.Namespace) -> dict:
    from bill2notion.notion.connect import connect
    from bill2notion.sinks.notion_direct import DirectWriter

    decision = _mode(args)
    if decision.mode != "direct":
        return {
            "mode": "mcp",
            "batch": args.batch,
            "instructions": (
                "用 Notion MCP 的 notion-query-data-sources（rows 模式）查询账单库中 "
                f"“Import Batch” 等于 “{args.batch}” 的行，确认数量后把这些页面移入回收站。"
            ),
            "query": {
                "mode": "rows",
                "filter": {
                    "type": "group",
                    "operator": "and",
                    "filters": [
                        {
                            "type": "property",
                            "property": "Import Batch",
                            "propertyType": "text",
                            "operator": "string_is",
                            "value": {"type": "exact", "value": args.batch},
                        }
                    ],
                },
                "filter_properties": ["Name", "Import Key"],
            },
        }
    bills, _ = _bills(connect(), _config(args), args.data_source_id)
    return DirectWriter(bills).rollback(args.batch, dry_run=args.dry_run)


def cmd_learn(args: argparse.Namespace) -> dict:
    """Propose (and with --apply, save) user rules from categories fixed in Notion."""
    from datetime import timedelta

    from bill2notion.notion.connect import base_categories, categories_from_options, connect
    from bill2notion.notion.rules_db import apply_learned, read_rules
    from bill2notion.pipeline.learn import propose

    if args.days < 1 or args.min_rows < 1:
        raise B2NError("bad_argument", "--days 和 --min-rows 至少为 1", exit_code=2)
    config = _config(args)
    client = connect()
    bills, rules_ds_id = _bills(client, config, args.data_source_id)
    if not rules_ds_id:
        raise B2NError(
            "no_rules_database",
            "没有找到商户规则库",
            "运行 b2n init --parent <Notion 页面链接> 建库，或在配置中填写 rules_data_source_id",
            exit_code=2,
        )
    categories = categories_from_options(
        base_categories(config), bills.select_options("category"), config
    )
    since = datetime.now(CHINA_TZ).date() - timedelta(days=args.days)
    report = propose(
        bills.recent_transactions(since),
        read_rules(client, rules_ds_id),
        categories,
        min_rows=args.min_rows,
    )
    proposals = report.proposals
    if args.only:
        wanted = set(args.only)
        proposals = [p for p in proposals if p.counterparty in wanted]
        report.proposals = proposals
    output: dict[str, Any] = {"since": since.isoformat(), **report.to_dict()}
    if args.apply:
        output["applied"] = apply_learned(client, rules_ds_id, proposals)
    elif proposals:
        output["next"] = [
            "确认清单后运行 b2n learn --apply 写入规则库（只写其中几个：加 --only <交易对方>，可重复）"
        ]
    return output


def cmd_classify(args: argparse.Namespace) -> dict:
    """Classify unknown merchants with the configured model, then apply."""
    from bill2notion.llm import LLMConfig, classify_merchants
    from bill2notion.workspace import load_result, write_json

    llm = LLMConfig.from_env()
    if llm is None:
        raise B2NError(
            "no_llm",
            "未配置模型",
            "设置 B2N_LLM_BASE_URL 和 B2N_LLM_MODEL（可指向本地 Ollama：http://localhost:11434/v1）",
            exit_code=2,
        )
    out_dir = _out_dir(args)
    result, meta = load_result(out_dir, base=True)
    categories = _categories_from_meta(meta, _config(args))
    answers = classify_merchants(result.unknown_merchants, categories, llm)
    path = out_dir / "classifications.json"
    write_json(path, answers)
    applied = cmd_apply(
        argparse.Namespace(config=args.config, classifications=str(path), out=str(out_dir))
    )
    return {"model": llm.model, "merchants": len(result.unknown_merchants), **applied}


def cmd_import(args: argparse.Namespace) -> tuple[dict, int]:
    """parse (+ model classification if configured) + push: for cron jobs and main.py."""
    from bill2notion.llm import LLMConfig

    out_dir = _out_dir(args)
    use_model = LLMConfig.from_env() is not None and not args.no_model
    parse_args = argparse.Namespace(
        config=args.config,
        mode="direct",
        file=args.file,
        password=args.password,
        existing=None,
        rules=None,
        categories=args.categories,
        data_source_id=args.data_source_id,
        rules_data_source_id=None,
        no_model=not use_model,
        mcp_multi_select="list",
        out=str(out_dir),
    )
    parsed = cmd_parse(parse_args)
    classified = None
    if use_model and parsed["unknown_merchants"]:
        classified = cmd_classify(argparse.Namespace(config=args.config, out=str(out_dir)))
    pushed, code = cmd_push(
        argparse.Namespace(
            config=args.config,
            dir=str(out_dir),
            data_source_id=args.data_source_id,
            batch=args.batch,
            concurrency=3,
        )
    )
    output = {
        "source": parsed["source"],
        "stats": classified["stats"] if classified else parsed["stats"],
        "warnings": parsed["warnings"],
        **pushed,
    }
    if classified:
        output["classify"] = {"model": classified["model"], **classified["apply"]}
    return output, code


def cmd_fetch_email(args: argparse.Namespace) -> tuple[dict, int]:
    from bill2notion.ingest.email_source import fetch_bills

    missing = [
        k for k in ("EMAIL_USERNAME", "EMAIL_PASSWORD", "EMAIL_IMAP_URL") if not os.environ.get(k)
    ]
    if missing:
        raise B2NError(
            "missing_email_config",
            f"缺少环境变量：{', '.join(missing)}",
            "在 .env 中配置邮箱（IMAP 授权码），或直接用 b2n parse 处理手动下载的账单",
            exit_code=2,
        )
    platforms = args.platform or ["wechatpay", "alipay"]
    bills = fetch_bills(
        platforms,
        username=os.environ["EMAIL_USERNAME"],
        password=os.environ["EMAIL_PASSWORD"],
        imap_host=os.environ["EMAIL_IMAP_URL"],
        dest=Path(args.dest),
    )
    output: dict[str, Any] = {"fetched": [b.to_dict() for b in bills]}
    code = 0
    if args.do_import:
        imports = []
        for bill in bills:
            try:
                result, rc = cmd_import(
                    argparse.Namespace(
                        config=args.config,
                        file=str(bill.path),
                        password=args.password or bill.password,
                        categories=None,
                        data_source_id=None,
                        batch=None,
                        no_model=False,
                        out=str(Path(args.out) / bill.platform),
                    )
                )
            except B2NError as err:
                result, rc = {"platform": bill.platform, **err.to_dict()}, err.exit_code
            imports.append(result)
            code = code or rc
        output["imports"] = imports
    return output, code


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--human", action="store_true", help="人读格式输出（默认 JSON）")
    common.add_argument("--config", help="配置文件路径（默认 ~/.config/bill2notion/config.toml）")
    common.add_argument("-v", "--verbose", action="count", default=0, help="在 stderr 输出日志")

    mode = argparse.ArgumentParser(add_help=False)
    mode.add_argument(
        "--mode", choices=("direct", "mcp"), help="强制直连或 MCP 模式（默认自动判断）"
    )

    parser = argparse.ArgumentParser(prog="b2n", description="把微信支付/支付宝账单导入 Notion")
    parser.add_argument("--version", action="version", version=f"bill2notion {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p = sub.add_parser(
        "doctor", parents=[common, mode], help="检查依赖、判断直连/MCP 模式、查找数据库"
    )
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser(
        "init", parents=[common], help="在 Notion 页面下建账单库和商户规则库，或纳管旧库"
    )
    p.add_argument("--parent", help="放数据库的 Notion 页面（链接或 ID）")
    p.add_argument("--adopt", help="纳管已有的账单数据库（链接或 ID）")
    p.add_argument("--categories", help="分类：逗号分隔或 YAML 文件")
    p.add_argument("--no-backfill", action="store_true", help="纳管时不回填历史行的 Import Key")
    p.add_argument("--no-save", action="store_true", help="不写本地配置文件")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("schema", parents=[common], help="输出建库 DDL（MCP 模式）或 JSON Schema")
    p.add_argument(
        "--ddl", action="store_true", help="输出 notion-create-database 用的 CREATE TABLE（默认）"
    )
    p.add_argument(
        "--json-schema", action="store_true", help="输出 ParseResult / Transaction 的 JSON Schema"
    )
    p.add_argument("--categories", help="分类：逗号分隔或 YAML 文件")
    p.set_defaults(func=cmd_schema)

    p = sub.add_parser(
        "parse", parents=[common, mode], help="流水线 1–6：读取、解析、规范化、清洗、规则分类、去重"
    )
    p.add_argument("file", help="账单文件：.zip / .xlsx / .csv")
    p.add_argument("--password", help="zip 解压密码（也可用环境变量 B2N_ZIP_PASSWORD）")
    p.add_argument(
        "--existing", nargs="+", help="已有记录文件，可多个或通配符（MCP 模式由 agent 查询后保存）"
    )
    p.add_argument("--rules", help="商户规则文件（MCP 模式由 agent 从规则库导出）")
    p.add_argument("--categories", help="分类：逗号分隔或 YAML 文件（默认以数据库选项为准）")
    p.add_argument("--data-source-id", help="账单库 data source id")
    p.add_argument("--rules-data-source-id", help="商户规则库 data source id（MCP 模式写新规则用）")
    p.add_argument(
        "--no-model", action="store_true", help="不交给模型：未知商户直接标记 needs_review"
    )
    p.add_argument(
        "--mcp-multi-select",
        choices=("list", "json"),
        default="list",
        help="MCP 模式多选字段格式：list（默认）或 json 字符串（若 notion-create-pages 拒收 Flags 再试）",
    )
    p.add_argument("--out", default="out", help="输出目录（默认 out）")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("queries", parents=[common], help="MCP 模式：生成去重和规则所需的查询")
    p.add_argument("file", help="账单文件：.zip / .xlsx / .csv")
    p.add_argument("--password", help="zip 解压密码（也可用环境变量 B2N_ZIP_PASSWORD）")
    p.add_argument("--data-source-id", help="账单库 data source id")
    p.add_argument("--rules-data-source-id", help="商户规则库 data source id")
    p.add_argument(
        "--max-rows", type=int, default=80, help="每个查询窗口最多包含的账单行数（默认 80）"
    )
    p.add_argument("--out", default="out", help="输出目录（默认 out）")
    p.set_defaults(func=cmd_queries)

    p = sub.add_parser("apply", parents=[common], help="校验并合并模型给出的分类，生成待写入批次")
    p.add_argument("--classifications", required=True, help="classifications.json")
    p.add_argument("--out", default="out", help="parse 的输出目录")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("summary", parents=[common], help="按分类、按标记汇总，供向用户汇报")
    p.add_argument("dir", nargs="?", default="out", help="parse 的输出目录")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("push", parents=[common], help="直连模式写入 Notion")
    p.add_argument("dir", nargs="?", default="out", help="parse 的输出目录")
    p.add_argument("--data-source-id", help="账单库 data source id（默认用 parse 时的）")
    p.add_argument("--batch", help="Import Batch 标识（默认 “时间 平台”）")
    p.add_argument("--concurrency", type=int, default=3, help="并发写入数（默认 3）")
    p.set_defaults(func=cmd_push)

    p = sub.add_parser(
        "learn",
        parents=[common],
        help="从你在 Notion 里改过的分类学习商户规则（默认只列出，--apply 才写入）",
    )
    p.add_argument("--days", type=int, default=90, help="扫描最近多少天的账单行（默认 90）")
    p.add_argument(
        "--min-rows", type=int, default=1, help="同一交易对方至少几行一致才学习（默认 1）"
    )
    p.add_argument("--apply", action="store_true", help="把清单写入商户规则库（Source 为用户）")
    p.add_argument("--only", action="append", help="只处理这个交易对方，可重复")
    p.add_argument("--data-source-id", help="账单库 data source id")
    p.set_defaults(func=cmd_learn)

    p = sub.add_parser(
        "rollback", parents=[common, mode], help="把某个 Import Batch 的行移入回收站"
    )
    p.add_argument("--batch", required=True, help="Import Batch 标识")
    p.add_argument("--dry-run", action="store_true", help="只列出，不删除")
    p.add_argument("--data-source-id", help="账单库 data source id")
    p.set_defaults(func=cmd_rollback)

    p = sub.add_parser(
        "import", parents=[common], help="直连模式一步完成 parse + push（定时任务用）"
    )
    p.add_argument("file", help="账单文件：.zip / .xlsx / .csv")
    p.add_argument("--password", help="zip 解压密码（也可用环境变量 B2N_ZIP_PASSWORD）")
    p.add_argument("--categories", help="分类：逗号分隔或 YAML 文件")
    p.add_argument("--data-source-id", help="账单库 data source id")
    p.add_argument("--batch", help="Import Batch 标识")
    p.add_argument("--no-model", action="store_true", help="即使配置了模型也不调用")
    p.add_argument("--out", default="out", help="输出目录（默认 out）")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser(
        "classify", parents=[common], help="用配置的模型（兼容 OpenAI 接口）给未知商户分类并 apply"
    )
    p.add_argument("--out", default="out", help="parse 的输出目录")
    p.set_defaults(func=cmd_classify)

    p = sub.add_parser(
        "fetch-email", parents=[common], help="（可选）从邮箱下载账单压缩包，可接着导入"
    )
    p.add_argument(
        "--platform", action="append", choices=("wechatpay", "alipay"), help="可重复；默认两个都取"
    )
    p.add_argument("--dest", default="data/attachment", help="压缩包保存目录")
    p.add_argument("--password", help="解压密码（默认从“<平台>解压密码123456”邮件中读取）")
    p.add_argument("--import", dest="do_import", action="store_true", help="下载后直接导入 Notion")
    p.add_argument("--out", default="out", help="导入时的输出目录")
    p.set_defaults(func=cmd_fetch_email)

    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", 0))
    load_dotenv(Path.cwd() / ".env")
    human = getattr(args, "human", False)
    try:
        outcome = args.func(args)
        code = 0
        if isinstance(outcome, tuple):
            outcome, code = outcome
        if outcome is not None:
            emit(outcome, human)
        return code
    except B2NError as err:
        emit(err.to_dict(), human)
        return err.exit_code
    except NotionError as err:
        hint = None
        if err.status == 401:
            hint = "NOTION_TOKEN 无效或已被撤销"
        elif err.status in (403, 404):
            hint = "确认目标页面/数据库已在 ··· → Connections 中添加了你的集成"
        elif err.retryable:
            hint = "Notion 暂时不可用，稍后重试同一命令即可"
        emit({"error": {"code": f"notion_{err.code}", "message": err.message, "hint": hint}}, human)
        return 1
    except KeyboardInterrupt:
        emit(
            {
                "error": {
                    "code": "interrupted",
                    "message": "已中断",
                    "hint": "重新运行同一命令即可续传",
                }
            },
            human,
        )
        return 130
    except Exception as exc:  # pragma: no cover - last resort, keep JSON contract
        log.exception("unexpected error")
        emit(
            {
                "error": {
                    "code": "internal_error",
                    "message": f"{type(exc).__name__}: {exc}",
                    "hint": "加 -v 查看详细日志，并反馈 issue",
                }
            },
            human,
        )
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
