"""Decide between direct and MCP mode, and resolve the databases to use.

Direct mode needs ``NOTION_TOKEN`` and ``GET /v1/users/me`` answering within
5 seconds; otherwise the agent writes through the official Notion MCP.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from bill2notion.categories import Categories
from bill2notion.config import Config
from bill2notion.errors import B2NError
from bill2notion.notion.client import NOTION_VERSION, NotionClient, NotionError
from bill2notion.notion.init import DatabaseRef, find_managed
from bill2notion.notion.schema import FieldMap

PROBE_URL = "https://api.notion.com/v1/users/me"
PROBE_TIMEOUT = 5.0
MODES = ("direct", "mcp")


@dataclass
class ModeDecision:
    mode: str
    reason: str
    token_present: bool
    sdk_installed: bool

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "reason": self.reason,
            "token_present": self.token_present,
            "notion_client_installed": self.sdk_installed,
        }


def token() -> str | None:
    value = os.environ.get("NOTION_TOKEN", "").strip()
    return value or None


def sdk_installed() -> bool:
    try:
        import notion_client  # noqa: F401
    except ImportError:
        return False
    return True


def probe(api_token: str, timeout: float = PROBE_TIMEOUT) -> tuple[bool, str]:
    request = urllib.request.Request(
        PROBE_URL,
        headers={"Authorization": f"Bearer {api_token}", "Notion-Version": NOTION_VERSION},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            json.loads(response.read() or b"{}")
            return True, "api.notion.com reachable, token accepted"
    except urllib.error.HTTPError as err:
        if err.code == 401:
            return False, "NOTION_TOKEN 无效（401）"
        return False, f"api.notion.com returned {err.code}"
    except Exception as exc:  # timeouts, DNS, proxies in sandboxes
        return False, f"api.notion.com unreachable ({type(exc).__name__})"


def detect_mode(requested: str | None = None, *, do_probe=probe) -> ModeDecision:
    api_token = token()
    has_sdk = sdk_installed()
    if requested in MODES:
        return ModeDecision(requested, "forced by --mode", bool(api_token), has_sdk)
    if not api_token:
        return ModeDecision("mcp", "NOTION_TOKEN not set", False, has_sdk)
    ok, reason = do_probe(api_token)
    if not ok:
        return ModeDecision("mcp", reason, True, has_sdk)
    if not has_sdk:
        return ModeDecision(
            "mcp", 'notion-client not installed (pip install "bill2notion[notion]")', True, False
        )
    return ModeDecision("direct", reason, True, True)


def connect() -> NotionClient:
    api_token = token()
    if not api_token:
        raise B2NError(
            "no_token",
            "直连模式需要环境变量 NOTION_TOKEN",
            "在 https://www.notion.so/profile/integrations 创建内部集成并设置 NOTION_TOKEN，或改用 --mode mcp",
            exit_code=2,
        )
    return NotionClient.from_token(api_token)


def _ref_from_id(client: NotionClient, role: str, data_source_id: str) -> DatabaseRef | None:
    try:
        source = client.retrieve_data_source(data_source_id)
    except NotionError as err:
        if err.status in (400, 404):
            return None
        raise
    if source.get("in_trash") or source.get("archived"):
        return None
    return DatabaseRef(
        role=role,
        database_id=(source.get("parent") or {}).get("database_id") or "",
        data_source_id=source["id"],
    )


def resolve_databases(client: NotionClient, config: Config) -> dict[str, DatabaseRef | None]:
    """Config ids first (CLI), then discovery by description marker (Skill)."""
    refs: dict[str, DatabaseRef | None] = {}
    for role, cached in (
        ("bills", config.bills_data_source_id),
        ("rules", config.rules_data_source_id),
    ):
        ref = _ref_from_id(client, role, cached) if cached else None
        refs[role] = ref or find_managed(client, role)
    return refs


def field_map(config: Config) -> FieldMap:
    return FieldMap(dict(config.fields))


def base_categories(config: Config, override: str | None = None) -> Categories:
    """Preset or configured categories (before looking at the Notion options)."""
    if override:
        if os.path.isfile(override):
            return Categories.from_file(override)
        names = [n.strip() for n in override.replace("，", ",").split(",") if n.strip()]
        return Categories.preset().restricted_to(names)
    configured = {
        k: v for k, v in config.categories.items() if k in ("expense", "income", "neutral")
    }
    if configured:
        return Categories.from_mapping(configured)
    return Categories.preset()


def categories_from_options(base: Categories, options: list[str], config: Config) -> Categories:
    """The database's actual Category options win (minus ignored legacy ones)."""
    ignore = set(config.categories.get("ignore") or [])
    names = [o for o in options if o not in ignore]
    return base.restricted_to(names) if names else base
