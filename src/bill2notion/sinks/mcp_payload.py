"""Stage 7 (MCP mode) — hand rows to the agent for the official Notion MCP.

The official ``notion-create-pages`` tool takes SQLite-style flat property
values: dates split into ``date:<prop>:start`` / ``date:<prop>:is_datetime``,
numbers as numbers, checkboxes as ``__YES__`` / ``__NO__``, at most 100 pages
per call. All knowledge of that format lives in this module, so a change on
Notion's side is fixed here only.

Every ``pages_NNN.json`` holds ready-to-send tool arguments; the agent passes
``arguments`` unchanged and reports each batch.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from bill2notion.models import ParseResult, Transaction
from bill2notion.notion.properties import logical_values, select_name
from bill2notion.notion.schema import (
    FIELD_LABELS,
    MATCH_LABELS,
    SOURCE_LABELS,
    FieldMap,
    bill_fields,
)
from bill2notion.pipeline.classify import MerchantRule
from bill2notion.workspace import NEW_RULES, clear_batches, read_json, write_json

MAX_PAGES_PER_CALL = 100
TOOL = "notion-create-pages"
PLACEHOLDER_DS = "<账单库 data source id>"
PLACEHOLDER_RULES_DS = "<商户规则库 data source id>"
MULTI_SELECT_FORMATS = ("list", "json")
RICH_TEXT_LIMIT = 2000


def _multi(values: list[str], fmt: str) -> Any:
    names = [select_name(v) for v in values]
    return json.dumps(names, ensure_ascii=False) if fmt == "json" else names


def page_properties(
    tx: Transaction,
    *,
    batch: str | None = None,
    field_map: FieldMap | None = None,
    multi_select: str = "list",
) -> dict[str, Any]:
    field_map = field_map or FieldMap()
    values = logical_values(tx, batch)
    props: dict[str, Any] = {}
    for spec in bill_fields():
        name = field_map.name(spec)
        value = values[spec.logical]
        if name.lower() in ("id", "url"):
            name = f"userDefined:{name}"
        if spec.type == "date":
            props[f"date:{name}:start"] = value
            props[f"date:{name}:is_datetime"] = 1
        elif spec.type == "number":
            props[name] = value
        elif spec.type == "multi_select":
            if value:
                props[name] = _multi(value, multi_select)
        elif spec.type == "select":
            if value:
                props[name] = select_name(str(value))
        elif value:  # title / rich_text: skip empty strings
            props[name] = str(value)[:RICH_TEXT_LIMIT]
    return props


def rule_page_properties(rule: MerchantRule) -> dict[str, Any]:
    props: dict[str, Any] = {
        "Pattern": rule.pattern,
        "Match": MATCH_LABELS[rule.match],
        "Field": FIELD_LABELS[rule.field],
        "Source": SOURCE_LABELS[rule.source],
        "Hits": rule.hits,
        "Enabled": "__YES__" if rule.enabled else "__NO__",
    }
    if rule.merchant:
        props["Merchant"] = rule.merchant
    if rule.category:
        props["Category"] = rule.category
    return props


def _batches(
    out_dir: Path, prefix: str, data_source_id: str, pages: list[dict], extra: dict[str, Any]
) -> list[str]:
    clear_batches(out_dir, prefix)
    total = math.ceil(len(pages) / MAX_PAGES_PER_CALL)
    files: list[str] = []
    for index in range(total):
        chunk = pages[index * MAX_PAGES_PER_CALL : (index + 1) * MAX_PAGES_PER_CALL]
        path = out_dir / f"{prefix}_{index + 1:03d}.json"
        write_json(
            path,
            {
                "tool": TOOL,
                "batch": index + 1,
                "batches": total,
                "count": len(chunk),
                "data_source_id": data_source_id,
                **extra,
                "arguments": {
                    "parent": {"type": "data_source_id", "data_source_id": data_source_id},
                    "pages": chunk,
                },
            },
        )
        files.append(str(path))
    return files


def write_page_batches(out_dir: Path, result: ParseResult, meta: dict[str, Any]) -> dict[str, Any]:
    """Write pages_NNN.json (bills) and rules_pages_NNN.json (new agent rules)."""
    field_map = FieldMap(dict(meta.get("fields") or {}))
    fmt = meta.get("mcp_multi_select") or "list"
    batch = meta.get("import_batch")
    bills_ds = meta.get("bills_data_source_id") or PLACEHOLDER_DS
    # Rows whose status changed are not re-created in MCP mode (reported only).
    rows = [t for t in result.transactions if t.key not in result.updates]
    pages = [
        {"properties": page_properties(t, batch=batch, field_map=field_map, multi_select=fmt)}
        for t in rows
    ]
    files: dict[str, Any] = {
        "pages": _batches(out_dir, "pages", bills_ds, pages, {"import_batch": batch}),
    }
    rules_path = out_dir / NEW_RULES
    new_rules = (
        [MerchantRule.from_dict(r, "agent") for r in read_json(rules_path)]
        if rules_path.exists()
        else []
    )
    rules_ds = meta.get("rules_data_source_id") or PLACEHOLDER_RULES_DS
    rule_pages = [{"properties": rule_page_properties(r)} for r in new_rules]
    files["rules_pages"] = _batches(out_dir, "rules_pages", rules_ds, rule_pages, {})
    if bills_ds == PLACEHOLDER_DS and pages:
        files["warning"] = (
            "未提供账单库 data source id：发送前把 parent.data_source_id 换成真实值，或用 --data-source-id 重新运行"
        )
    return files
