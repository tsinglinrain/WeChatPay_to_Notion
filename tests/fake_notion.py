"""In-memory fake of the Notion API (version 2025-09-03) for offline tests.

Implements just the endpoints bill2notion uses, with realistic shapes:
databases contain data sources, page property values come back with
``type``/``plain_text``, unknown properties are rejected with 400, select
options are auto-created on write, and failures can be injected.
"""

from __future__ import annotations

import copy
import itertools
import uuid

from bill2notion.notion.client import NotionError


def _rt(text: str) -> list[dict]:
    return [{"type": "text", "text": {"content": text}, "plain_text": text}] if text else []


class FakeNotion:
    def __init__(self):
        self.pages: dict[str, dict] = {}  # all pages, including plain parent pages
        self.databases: dict[str, dict] = {}
        self.data_sources: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.failures: list[tuple[str | None, str | None, NotionError]] = []
        self._ids = itertools.count(1)

    # -- helpers for tests ---------------------------------------------------
    def new_id(self) -> str:
        return str(uuid.UUID(int=next(self._ids)))

    def add_parent_page(self, title: str = "记账") -> str:
        page_id = self.new_id()
        self.pages[page_id] = {
            "object": "page",
            "id": page_id,
            "parent": {"type": "workspace"},
            "properties": {},
            "in_trash": False,
        }
        return page_id

    def fail(
        self,
        error: NotionError,
        *,
        method: str | None = None,
        path_prefix: str | None = None,
        times: int = 1,
    ):
        for _ in range(times):
            self.failures.append((method, path_prefix, error))

    def rows(self, data_source_id: str, include_trash: bool = False) -> list[dict]:
        return [
            p
            for p in self.pages.values()
            if p.get("parent", {}).get("data_source_id") == data_source_id
            and (include_trash or not p["in_trash"])
        ]

    def count(self, method: str, prefix: str) -> int:
        return sum(1 for m, p in self.calls if m == method and p.startswith(prefix))

    # -- transport ------------------------------------------------------------
    def request(
        self, method: str, path: str, body: dict | None = None, query: dict | None = None
    ) -> dict:
        self.calls.append((method, path))
        for i, (m, prefix, err) in enumerate(self.failures):
            if (m is None or m == method) and (prefix is None or path.startswith(prefix)):
                del self.failures[i]
                raise err
        body = copy.deepcopy(body or {})
        parts = path.split("/")
        if path == "users/me":
            return {"object": "user", "id": "bot", "type": "bot", "name": "Bill2Notion test"}
        if path == "search":
            return self._search(body)
        if path == "databases" and method == "POST":
            return self._create_database(body)
        if parts[0] == "databases" and method == "GET":
            return self._database(parts[1])
        if parts[0] == "databases" and method == "PATCH":
            db = self._get(self.databases, parts[1])
            for k in ("title", "description"):
                if k in body:
                    db[k] = body[k]
            return self._database(parts[1])
        if parts[0] == "data_sources" and len(parts) == 3 and parts[2] == "query":
            return self._query(parts[1], body, query or {})
        if parts[0] == "data_sources" and method == "GET":
            return copy.deepcopy(self._get(self.data_sources, parts[1]))
        if parts[0] == "data_sources" and method == "PATCH":
            return self._update_data_source(parts[1], body)
        if path == "pages" and method == "POST":
            return self._create_page(body)
        if parts[0] == "pages" and method == "PATCH":
            return self._update_page(parts[1], body)
        raise NotionError(400, "invalid_request_url", f"fake: unsupported {method} {path}")

    # -- endpoints ------------------------------------------------------------
    def _get(self, table: dict, key: str) -> dict:
        key = (
            key
            if key in table
            else str(uuid.UUID(key.replace("-", "")))
            if len(key.replace("-", "")) == 32
            else key
        )
        if key not in table:
            raise NotionError(404, "object_not_found", f"Could not find {key}")
        return table[key]

    def _schema(self, properties: dict) -> dict:
        schema = {}
        for name, spec in properties.items():
            ((kind, config),) = spec.items()
            entry = {
                "id": self.new_id()[:8],
                "name": name,
                "type": kind,
                kind: copy.deepcopy(config),
            }
            if kind in ("select", "multi_select"):
                entry[kind].setdefault("options", [])
            schema[name] = entry
        return schema

    def _create_database(self, body: dict) -> dict:
        parent = body["parent"]
        if parent.get("page_id") not in self.pages:
            raise NotionError(404, "object_not_found", "parent page not shared with integration")
        db_id, ds_id = self.new_id(), self.new_id()
        properties = body.get("initial_data_source", {}).get("properties") or {
            "Name": {"title": {}}
        }
        self.databases[db_id] = {
            "object": "database",
            "id": db_id,
            "title": body.get("title") or [],
            "description": body.get("description") or [],
            "parent": parent,
            "data_sources": [ds_id],
        }
        title = "".join(t["text"]["content"] for t in body.get("title") or [])
        self.data_sources[ds_id] = {
            "object": "data_source",
            "id": ds_id,
            "title": _rt(title),
            "parent": {"type": "database_id", "database_id": db_id},
            "database_parent": parent,
            "properties": self._schema(properties),
        }
        return self._database(db_id)

    def _database(self, db_id: str) -> dict:
        db = copy.deepcopy(self._get(self.databases, db_id))
        db["data_sources"] = [
            {"id": ds, "name": "".join(t["plain_text"] for t in self.data_sources[ds]["title"])}
            for ds in db["data_sources"]
        ]
        for key in ("title", "description"):
            db[key] = [
                {**t, "plain_text": t.get("plain_text") or t.get("text", {}).get("content", "")}
                for t in db[key]
            ]
        return db

    def _search(self, body: dict) -> dict:
        query = body.get("query", "")
        results = [
            copy.deepcopy(ds)
            for ds in self.data_sources.values()
            if query in "".join(t["plain_text"] for t in ds["title"])
        ]
        return {"object": "list", "results": results, "has_more": False, "next_cursor": None}

    def _update_data_source(self, ds_id: str, body: dict) -> dict:
        ds = self._get(self.data_sources, ds_id)
        for name, spec in (body.get("properties") or {}).items():
            if spec is None:
                ds["properties"].pop(name, None)
                continue
            ((kind, config),) = spec.items()
            if name in ds["properties"] and ds["properties"][name]["type"] == kind:
                ds["properties"][name][kind] = copy.deepcopy(config)
                if kind in ("select", "multi_select"):
                    ds["properties"][name][kind].setdefault("options", [])
            else:
                ds["properties"].update(self._schema({name: spec}))
        return copy.deepcopy(ds)

    def _value(self, ds: dict, name: str, value: dict) -> dict:
        if name not in ds["properties"]:
            raise NotionError(400, "validation_error", f"{name} is not a property that exists.")
        prop = ds["properties"][name]
        kind = prop["type"]
        if kind not in value:
            raise NotionError(400, "validation_error", f"{name} is expected to be {kind}.")
        raw = value[kind]
        if kind in ("title", "rich_text"):
            text = "".join(t["text"]["content"] for t in raw)
            return {"id": prop["id"], "type": kind, kind: _rt(text)}
        if kind == "select":
            if raw is not None:
                if "," in raw["name"]:
                    raise NotionError(
                        400, "validation_error", "select option names cannot contain commas"
                    )
                opts = prop["select"]["options"]
                if raw["name"] not in [o["name"] for o in opts]:
                    opts.append({"name": raw["name"], "color": "default"})
            return {"id": prop["id"], "type": kind, kind: raw}
        if kind == "multi_select":
            opts = prop["multi_select"]["options"]
            for item in raw:
                if item["name"] not in [o["name"] for o in opts]:
                    opts.append({"name": item["name"], "color": "default"})
            return {"id": prop["id"], "type": kind, kind: raw}
        if kind == "date" and raw and raw.get("time_zone") and "+" in raw.get("start", "")[10:]:
            raise NotionError(
                400, "validation_error", "time_zone must not be combined with an offset"
            )
        return {"id": prop["id"], "type": kind, kind: raw}

    def _create_page(self, body: dict) -> dict:
        ds_id = body["parent"].get("data_source_id")
        ds = self._get(self.data_sources, ds_id)
        props = {name: self._value(ds, name, v) for name, v in body.get("properties", {}).items()}
        page_id = self.new_id()
        page = {
            "object": "page",
            "id": page_id,
            "parent": {"type": "data_source_id", "data_source_id": ds["id"]},
            "properties": props,
            "in_trash": False,
        }
        self.pages[page_id] = page
        return copy.deepcopy(page)

    def _update_page(self, page_id: str, body: dict) -> dict:
        page = self._get(self.pages, page_id)
        if "properties" in body:
            ds = self.data_sources[page["parent"]["data_source_id"]]
            for name, v in body["properties"].items():
                page["properties"][name] = self._value(ds, name, v)
        if "in_trash" in body:
            page["in_trash"] = bool(body["in_trash"])
        return copy.deepcopy(page)

    # -- query -----------------------------------------------------------------
    def _query(self, ds_id: str, body: dict, query: dict) -> dict:
        ds = self._get(self.data_sources, ds_id)
        rows = [p for p in self.rows(ds["id"]) if self._match(p, body.get("filter"))]
        size = int(body.get("page_size") or 100)
        start = int(body.get("start_cursor") or 0)
        chunk = rows[start : start + size]
        wanted_ids = set(query.get("filter_properties") or [])
        out = []
        for page in chunk:
            page = copy.deepcopy(page)
            if wanted_ids:
                page["properties"] = {
                    n: v for n, v in page["properties"].items() if v["id"] in wanted_ids
                }
            out.append(page)
        more = start + size < len(rows)
        return {
            "object": "list",
            "results": out,
            "has_more": more,
            "next_cursor": str(start + size) if more else None,
        }

    def _match(self, page: dict, flt: dict | None) -> bool:
        if not flt:
            return True
        if "and" in flt:
            return all(self._match(page, f) for f in flt["and"])
        if "or" in flt:
            return any(self._match(page, f) for f in flt["or"])
        prop = page["properties"].get(flt["property"])
        kind, cond = next((k, v) for k, v in flt.items() if k != "property")
        value = prop[prop["type"]] if prop else None
        if kind in ("rich_text", "title"):
            text = "".join(t["plain_text"] for t in value or [])
            if "equals" in cond:
                return text == cond["equals"]
            if "is_empty" in cond:
                return text == ""
            if "is_not_empty" in cond:
                return text != ""
        if kind == "date":
            start = (value or {}).get("start", "")[:10]
            if not start:
                return False
            if "on_or_after" in cond and start < cond["on_or_after"][:10]:
                return False
            return not ("on_or_before" in cond and start > cond["on_or_before"][:10])
        if kind == "select":
            return (value or {}).get("name") == cond.get("equals")
        if kind == "checkbox":
            return bool(value) == cond.get("equals")
        raise NotImplementedError(flt)
