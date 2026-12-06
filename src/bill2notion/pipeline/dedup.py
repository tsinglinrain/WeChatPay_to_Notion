"""Stage 6 — dedup: compare against keys already in the ledger.

The existing set comes from a direct Notion query, or — in MCP mode — from a
file the agent saved after querying with the official Notion MCP. The file
format is deliberately lenient (see :func:`parse_existing`).
"""

from __future__ import annotations

import glob
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bill2notion.errors import B2NError
from bill2notion.models import PLATFORM_LABELS, Transaction, make_key

_PLATFORM_BY_LABEL = {label.lower(): code for code, label in PLATFORM_LABELS.items()}
_PLATFORM_BY_LABEL.update({code: code for code in PLATFORM_LABELS})
_UUID_RE = re.compile(r"([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})", re.I)

_KEY_FIELDS = ("key", "Import Key", "import_key")
_PLATFORM_FIELDS = ("From", "from", "platform")
_TXID_FIELDS = ("Transaction Number", "transaction_number", "transaction_id")
_PAGE_FIELDS = ("page_id", "id", "url")
_STATUS_FIELDS = ("Status", "status")


@dataclass
class ExistingRow:
    key: str
    page_id: str | None = None
    status: str | None = None
    # Read in direct mode only (None: unknown), to update a row without undoing
    # what the user changed in Notion.
    flags: list[str] | None = None
    category: str | None = None


@dataclass
class DedupResult:
    new: list[Transaction] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    # rows whose status changed since the last import
    updates: dict[str, str] = field(default_factory=dict)  # key -> page id (direct mode)
    status_changed: list[str] = field(default_factory=list)  # keys (reported in MCP mode)
    in_file_duplicates: list[str] = field(default_factory=list)


def _first(row: dict, names: tuple[str, ...]) -> Any:
    for name in names:
        value = row.get(name)
        if value not in (None, ""):
            return value
    return None


def _text(value: Any) -> str:
    if isinstance(value, list):  # MCP rows may return rich text as a list of strings
        value = "".join(str(v) for v in value)
    return str(value).strip()


def page_id_from(value: Any) -> str | None:
    if not value:
        return None
    match = _UUID_RE.search(str(value))
    return match.group(1) if match else None


def platform_from_label(label: str) -> str | None:
    return _PLATFORM_BY_LABEL.get(label.strip().lower())


def existing_row_from_dict(row: dict) -> ExistingRow | None:
    key = _first(row, _KEY_FIELDS)
    if key:
        key = _text(key)
    else:
        platform = _first(row, _PLATFORM_FIELDS)
        txid = _first(row, _TXID_FIELDS)
        code = platform_from_label(_text(platform)) if platform else None
        if not (code and txid):
            return None
        key = make_key(code, _text(txid))
    status = _first(row, _STATUS_FIELDS)
    return ExistingRow(
        key=key,
        page_id=page_id_from(_first(row, _PAGE_FIELDS)),
        status=_text(status) if status is not None else None,
    )


def parse_existing(data: Any) -> dict[str, ExistingRow]:
    """Accepts any of:

    * ``["wechatpay:420...", ...]``
    * ``{"keys": [...]}``
    * ``[{"Import Key": ..., "Status": ..., "url": ...}, ...]`` (MCP rows output)
    * ``[{"From": "WeChatPay", "Transaction Number": ...}, ...]`` (legacy rows)
    * ``{"results"|"rows"|"data": [...]}`` wrapping any of the above
    """
    if isinstance(data, dict):
        for name in ("keys", "results", "rows", "data", "existing"):
            if name in data:
                return parse_existing(data[name])
        raise B2NError(
            "bad_existing_file", "existing 文件格式无法识别", "应为 key 列表或行对象列表"
        )
    if not isinstance(data, list):
        raise B2NError(
            "bad_existing_file", "existing 文件格式无法识别", "应为 key 列表或行对象列表"
        )
    rows: dict[str, ExistingRow] = {}
    for item in data:
        if isinstance(item, str):
            if item.strip():
                rows[item.strip()] = ExistingRow(key=item.strip())
        elif isinstance(item, dict):
            props = item.get("properties") if isinstance(item.get("properties"), dict) else None
            row = existing_row_from_dict({**item, **props} if props else item)
            if row:
                rows[row.key] = row
    return rows


def load_existing(path: str | Path | list) -> dict[str, ExistingRow]:
    """One file, or several (e.g. one per MCP query window) merged; globs expanded."""
    if isinstance(path, (list, tuple)):
        merged: dict[str, ExistingRow] = {}
        for item in _expand(path):
            merged.update(load_existing(item))
        return merged
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise B2NError(
            "file_not_found", f"找不到 existing 文件：{Path(path).name}", exit_code=2
        ) from None
    except json.JSONDecodeError as exc:
        raise B2NError("bad_existing_file", f"existing 文件不是合法 JSON：{exc.msg}") from exc
    return parse_existing(data)


def _expand(paths) -> list[Path]:
    files: list[Path] = []
    for item in paths:
        text = str(item)
        if any(ch in text for ch in "*?["):
            found = sorted(glob.glob(text))
            if not found:
                raise B2NError(
                    "file_not_found", f"没有匹配 {Path(text).name} 的 existing 文件", exit_code=2
                )
            files.extend(Path(f) for f in found)
        else:
            files.append(Path(text))
    return files


def dedup(transactions: list[Transaction], existing: dict[str, ExistingRow]) -> DedupResult:
    result = DedupResult()
    seen: set[str] = set()
    for tx in transactions:
        key = tx.key
        if key in seen:
            result.in_file_duplicates.append(key)
            continue
        seen.add(key)
        row = existing.get(key)
        if row is None:
            result.new.append(tx)
            continue
        result.duplicates.append(key)
        if row.status is not None and row.status != tx.status:
            result.status_changed.append(key)
            if row.page_id:
                result.updates[key] = row.page_id
    return result
