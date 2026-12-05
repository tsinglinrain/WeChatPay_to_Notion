"""Create, find and adopt the two Notion databases (direct mode).

* Each database description carries a marker (``bill2notion:bills:v1`` /
  ``bill2notion:rules:v1``). Discovery searches by title and checks the
  marker, so running ``init`` twice never creates a second copy.
* Adopting an existing (old template) database only adds missing fields,
  options and the marker — nothing is deleted or renamed — and backfills
  ``Import Key`` on historical rows so dedup also covers them.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.models import make_key
from bill2notion.notion.client import NotionClient, NotionError, notion_id, page_values, plain_text
from bill2notion.notion.schema import (
    BILLS_DESCRIPTION,
    BILLS_MARKER,
    BILLS_TITLE,
    RULES_DESCRIPTION,
    RULES_MARKER,
    RULES_TITLE,
    FieldMap,
    FieldSpec,
    api_property,
    bill_fields,
    rule_fields,
)
from bill2notion.pipeline.dedup import platform_from_label

log = logging.getLogger("bill2notion.init")

ROLES = {
    "bills": (BILLS_TITLE, BILLS_MARKER, BILLS_DESCRIPTION, "🧾"),
    "rules": (RULES_TITLE, RULES_MARKER, RULES_DESCRIPTION, "🏷️"),
}


@dataclass
class DatabaseRef:
    role: str
    database_id: str
    data_source_id: str
    title: str = ""
    parent_page_id: str | None = None
    created: bool = False
    added_fields: list[str] = field(default_factory=list)
    added_options: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "database_id": self.database_id,
            "data_source_id": self.data_source_id,
            "title": self.title,
            "created": self.created,
            "added_fields": self.added_fields,
            "added_options": self.added_options,
            "warnings": self.warnings,
            "url": f"https://www.notion.so/{self.database_id.replace('-', '')}",
        }


def _fields_for(role: str, categories: Categories) -> list[FieldSpec]:
    return bill_fields(categories) if role == "bills" else rule_fields(categories)


def _not_shared_hint(err: NotionError) -> B2NError:
    return B2NError(
        "notion_access_denied",
        f"无法访问该 Notion 页面/数据库（{err.status} {err.code}）",
        "在 Notion 中打开该页面，右上角 ··· → Connections（连接）→ 添加你的集成，然后重试",
    )


FALLBACK_SCAN_LIMIT = 50


def find_managed(client: NotionClient, role: str) -> DatabaseRef | None:
    """Find the database for ``role`` by its description marker.

    Searches by the default title first; an adopted database keeps its own
    title, so if that finds nothing, scan the data sources shared with the
    integration (capped at FALLBACK_SCAN_LIMIT).
    """
    title, _, _, _ = ROLES[role]
    ref = _find_marked(client, role, client.search_data_sources(title))
    if ref is None:
        others = [
            ds for ds in client.search_data_sources("") if title not in plain_text(ds.get("title"))
        ]
        ref = _find_marked(client, role, others[:FALLBACK_SCAN_LIMIT])
    return ref


def _find_marked(client: NotionClient, role: str, sources: list[dict]) -> DatabaseRef | None:
    marker = ROLES[role][1]
    for ds in sources:
        parent = ds.get("parent") or {}
        database_id = parent.get("database_id")
        if ds.get("in_trash") or ds.get("archived") or not database_id:
            continue
        found = marker in plain_text(ds.get("description"))
        database: dict = {}
        if not found:
            try:
                database = client.retrieve_database(database_id)
            except NotionError:
                continue
            if database.get("in_trash"):
                continue
            found = marker in plain_text(database.get("description"))
        if found:
            db_parent = ds.get("database_parent") or database.get("parent") or {}
            return DatabaseRef(
                role=role,
                database_id=database_id,
                data_source_id=ds["id"],
                title=plain_text(ds.get("title")),
                parent_page_id=db_parent.get("page_id"),
            )
    return None


def ensure_fields(
    client: NotionClient,
    ref: DatabaseRef,
    fields: list[FieldSpec],
    field_map: FieldMap,
) -> None:
    """Add missing properties and missing preset select options. Never deletes."""
    schema = client.retrieve_data_source(ref.data_source_id).get("properties") or {}
    updates: dict[str, dict] = {}
    for spec in fields:
        name = field_map.name(spec)
        existing = schema.get(name)
        if existing is None:
            if spec.type == "title":
                title_name = next((n for n, p in schema.items() if p.get("type") == "title"), None)
                ref.warnings.append(
                    f'标题字段名为“{title_name}”而非“{name}”，请在配置 [fields] 中写 title = "{title_name}"'
                )
                continue
            updates[name] = api_property(spec)
            ref.added_fields.append(name)
            continue
        if existing.get("type") != spec.type:
            ref.warnings.append(
                f"字段“{name}”类型为 {existing.get('type')}，期望 {spec.type}；未修改，写入时将跳过该字段"
            )
            continue
        if spec.type in ("select", "multi_select") and spec.options:
            current = (existing.get(spec.type) or {}).get("options") or []
            have = {o.get("name") for o in current}
            missing = [(n, c) for n, c in spec.options if n not in have]
            if missing:
                options = [{k: o[k] for k in ("id", "name", "color") if k in o} for o in current]
                options += [{"name": n, "color": c} for n, c in missing]
                updates[name] = {spec.type: {"options": options}}
                ref.added_options[name] = [n for n, _ in missing]
    if updates:
        client.update_data_source(ref.data_source_id, properties=updates)


def create_database(
    client: NotionClient, role: str, parent_page_id: str, categories: Categories
) -> DatabaseRef:
    title, _, description, icon = ROLES[role]
    properties = {spec.name: api_property(spec) for spec in _fields_for(role, categories)}
    try:
        database = client.create_database(
            parent_page_id=parent_page_id,
            title=title,
            description=description,
            properties=properties,
            icon=icon,
        )
    except NotionError as err:
        if err.status in (403, 404):
            raise _not_shared_hint(err) from err
        raise
    sources = database.get("data_sources") or []
    if not sources:
        raise B2NError(
            "notion_unexpected",
            "Notion 没有返回新数据库的 data source",
            "请确认使用 2025-09-03 及以后的 API 版本",
        )
    return DatabaseRef(
        role=role,
        database_id=database["id"],
        data_source_id=sources[0]["id"],
        title=title,
        parent_page_id=parent_page_id,
        created=True,
    )


def init_databases(
    client: NotionClient,
    parent: str,
    categories: Categories | None = None,
    field_map: FieldMap | None = None,
) -> dict[str, DatabaseRef]:
    """``b2n init --parent <page>``: reuse marked databases or create them."""
    categories = categories or Categories.preset()
    field_map = field_map or FieldMap()
    parent_page_id = notion_id(parent)
    refs: dict[str, DatabaseRef] = {}
    for role in ("bills", "rules"):
        ref = find_managed(client, role)
        if ref is None:
            ref = create_database(client, role, parent_page_id, categories)
        else:
            ensure_fields(
                client,
                ref,
                _fields_for(role, categories),
                field_map if role == "bills" else FieldMap(),
            )
        refs[role] = ref
    return refs


def resolve_database(client: NotionClient, link: str) -> tuple[str, str, dict]:
    """A database or data source link -> (database_id, data_source_id, database object)."""
    target = notion_id(link)
    try:
        database = client.retrieve_database(target)
        sources = database.get("data_sources") or []
        if not sources:
            raise B2NError("notion_unexpected", "该数据库没有 data source")
        if len(sources) > 1:
            log.warning("database has %d data sources; using the first", len(sources))
        return database["id"], sources[0]["id"], database
    except NotionError as err:
        if err.status not in (400, 404):
            raise
    try:
        source = client.retrieve_data_source(target)
    except NotionError as err:
        raise _not_shared_hint(err) from err
    database_id = (source.get("parent") or {}).get("database_id")
    return database_id, source["id"], client.retrieve_database(database_id)


def adopt_database(
    client: NotionClient,
    link: str,
    *,
    categories: Categories | None = None,
    field_map: FieldMap | None = None,
    parent: str | None = None,
    backfill: bool = True,
) -> dict[str, Any]:
    """``b2n init --adopt <link>``: take over an existing (old template) ledger."""
    categories = categories or Categories.preset()
    field_map = field_map or FieldMap()
    database_id, data_source_id, database = resolve_database(client, link)
    ref = DatabaseRef(
        role="bills",
        database_id=database_id,
        data_source_id=data_source_id,
        title=plain_text(database.get("title")),
        parent_page_id=(database.get("parent") or {}).get("page_id"),
    )
    before = client.retrieve_data_source(data_source_id).get("properties") or {}
    category_name = field_map.name(next(f for f in bill_fields() if f.logical == "category"))
    legacy_options = [
        o.get("name")
        for o in ((before.get(category_name) or {}).get("select") or {}).get("options") or []
    ]
    ensure_fields(client, ref, bill_fields(categories), field_map)

    description = plain_text(database.get("description"))
    if BILLS_MARKER not in description:
        text = f"{description}\n{BILLS_DESCRIPTION}".strip()
        client.update_database(
            database_id, description=[{"type": "text", "text": {"content": text}}]
        )

    rules = find_managed(client, "rules")
    parent_page_id = notion_id(parent) if parent else ref.parent_page_id
    if rules is None and parent_page_id:
        rules = create_database(client, "rules", parent_page_id, categories)
    elif rules is None:
        ref.warnings.append(
            "账单库不在普通页面下，未创建商户规则库；请运行 b2n init --parent <页面> 创建"
        )
    else:
        ensure_fields(client, rules, rule_fields(categories), FieldMap())

    backfilled = backfill_import_keys(client, data_source_id, field_map) if backfill else None
    return {
        "bills": ref,
        "rules": rules,
        "legacy_category_options": [o for o in legacy_options if o not in categories],
        "backfill": backfilled,
    }


def backfill_import_keys(
    client: NotionClient, data_source_id: str, field_map: FieldMap | None = None
) -> dict[str, int]:
    """Fill ``Import Key`` from From + Transaction Number on rows that lack it."""
    field_map = field_map or FieldMap()
    specs = {f.logical: f for f in bill_fields()}
    key_name = field_map.name(specs["key"])
    from_name = field_map.name(specs["platform"])
    txid_name = field_map.name(specs["transaction_id"])
    rows = list(
        client.query(data_source_id, filter={"property": key_name, "rich_text": {"is_empty": True}})
    )

    todo: list[tuple[str, str]] = []
    skipped = 0
    for page in rows:
        values = page_values(page)
        platform = platform_from_label(values.get(from_name) or "")
        txid = (values.get(txid_name) or "").strip()
        if platform and txid:
            todo.append((page["id"], make_key(platform, txid)))
        else:
            skipped += 1

    failed = 0

    def update(item: tuple[str, str]) -> bool:
        page_id, key = item
        try:
            client.update_page(
                page_id, properties={key_name: {"rich_text": [{"text": {"content": key}}]}}
            )
            return True
        except NotionError as err:
            log.warning("backfill failed for a row: %s", err.code)
            return False

    with ThreadPoolExecutor(max_workers=3) as pool:
        for ok in pool.map(update, todo):
            failed += 0 if ok else 1
    return {
        "scanned": len(rows),
        "updated": len(todo) - failed,
        "skipped": skipped,
        "failed": failed,
    }
