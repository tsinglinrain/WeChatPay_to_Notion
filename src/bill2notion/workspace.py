"""The ``out/`` directory shared by parse → apply → push → summary.

Files written here are for the script, not for the agent to edit:

* ``parse_result.json``  full ParseResult (transactions incl. raw rows)
* ``parse_result.base.json``  the same, as parse left it (apply starts here)
* ``meta.json``          mode, data source ids, categories, import batch
* ``unknown_merchants.json``  what a model should classify
* ``pages_NNN.json``     MCP mode: batches for notion-create-pages
* ``rules_pages_NNN.json``   MCP mode: new agent rules for the rules database
* ``new_rules.json``     direct mode: rules to save on push
* ``push_result.json`` / ``failed.jsonl``  direct mode write report
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bill2notion.errors import B2NError
from bill2notion.models import ParseResult

PARSE_RESULT = "parse_result.json"
BASE_RESULT = "parse_result.base.json"  # pristine parse output, the input of apply
META = "meta.json"
UNKNOWN = "unknown_merchants.json"
NEW_RULES = "new_rules.json"
PUSH_RESULT = "push_result.json"
FAILED = "failed.jsonl"


def write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise B2NError(
            "missing_output",
            f"找不到 {path.name}",
            f"先运行 b2n parse <账单文件> --out {path.parent}",
            exit_code=2,
        ) from None


def save_result(out_dir: Path, result: ParseResult, meta: dict[str, Any]) -> dict[str, str]:
    files = {
        "parse_result": write_json(out_dir / PARSE_RESULT, result.to_dict()),
        "meta": write_json(out_dir / META, meta),
        "unknown_merchants": write_json(
            out_dir / UNKNOWN, [m.to_dict() for m in result.unknown_merchants]
        ),
    }
    return {name: str(path) for name, path in files.items()}


def save_base(out_dir: Path, result: ParseResult) -> str:
    return str(write_json(out_dir / BASE_RESULT, result.to_dict()))


def load_result(out_dir: Path, *, base: bool = False) -> tuple[ParseResult, dict[str, Any]]:
    name = BASE_RESULT if base and (out_dir / BASE_RESULT).exists() else PARSE_RESULT
    result = ParseResult.from_dict(read_json(out_dir / name))
    meta_path = out_dir / META
    meta = read_json(meta_path) if meta_path.exists() else {}
    return result, meta


def clear_batches(out_dir: Path, prefix: str) -> None:
    for old in out_dir.glob(f"{prefix}_*.json"):
        old.unlink()
