"""Local configuration (CLI mode only; Skill mode rediscovers databases each run).

``~/.config/bill2notion/config.toml`` caches the data source ids found or
created by ``b2n init``, plus optional field-name mappings and categories::

    [notion]
    bills_data_source_id = "..."
    rules_data_source_id = "..."

    [fields]            # logical field -> your property name, if you renamed one
    category = "分类"

    [categories]        # optional: override the category list
    expense = ["餐饮", "交通"]
    ignore = ["商户消费"]   # old options in an adopted database that are not categories

Secrets are never stored here: the token comes from ``NOTION_TOKEN``.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

ENV_CONFIG = "B2N_CONFIG"
NOTION_KEYS = (
    "bills_database_id",
    "bills_data_source_id",
    "rules_database_id",
    "rules_data_source_id",
)


def config_path() -> Path:
    if os.environ.get(ENV_CONFIG):
        return Path(os.environ[ENV_CONFIG]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "bill2notion" / "config.toml"


@dataclass
class Config:
    path: Path
    notion: dict[str, str] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    categories: dict[str, list[str]] = field(default_factory=dict)

    @property
    def bills_data_source_id(self) -> str | None:
        return (
            self.notion.get("bills_data_source_id")
            or os.environ.get("NOTION_DATA_SOURCE_ID")
            or None
        )

    @property
    def rules_data_source_id(self) -> str | None:
        return self.notion.get("rules_data_source_id") or None

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# Bill2Notion configuration (written by `b2n init`; safe to edit)", ""]
        for section, values in (
            ("notion", self.notion),
            ("fields", self.fields),
            ("categories", self.categories),
        ):
            if not values:
                continue
            lines.append(f"[{section}]")
            for key, value in values.items():
                lines.append(f"{_toml_key(key)} = {_toml_value(value)}")
            lines.append("")
        self.path.write_text("\n".join(lines), encoding="utf-8")
        return self.path


def _toml_key(key: str) -> str:
    return (
        key
        if key.replace("_", "").replace("-", "").isalnum() and key.isascii()
        else json.dumps(key, ensure_ascii=False)
    )


def _toml_value(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path) if path else config_path()
    data: dict[str, Any] = {}
    if path.is_file():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Config(
        path=path,
        notion={k: str(v) for k, v in (data.get("notion") or {}).items() if v},
        fields={k: str(v) for k, v in (data.get("fields") or {}).items() if v},
        categories={
            k: [str(x) for x in v]
            for k, v in (data.get("categories") or {}).items()
            if isinstance(v, list)
        },
    )


def load_dotenv(path: str | Path = ".env") -> list[str]:
    """Minimal .env loader (KEY=VALUE lines); never overrides real env vars."""
    path = Path(path)
    loaded: list[str] = []
    if not path.is_file():
        return loaded
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
