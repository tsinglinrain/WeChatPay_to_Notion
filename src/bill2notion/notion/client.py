"""Notion API access for direct mode: rate limiting, retries, typed helpers.

Everything goes through a tiny :class:`Transport` interface
(``request(method, path, body, query)``) so tests can use an in-memory fake;
the real transport wraps notion-sdk-py (the ``[notion]`` extra) and pins API
version 2025-09-03 (databases contain data sources).
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

from bill2notion.errors import B2NError

NOTION_VERSION = "2025-09-03"
DEFAULT_RATE = 3.0  # Notion allows ~3 requests/second on average
DEFAULT_MAX_RETRIES = 5
RETRYABLE_STATUS = {409, 429, 500, 502, 503, 504, 529}

log = logging.getLogger("bill2notion.notion")


class NotionError(Exception):
    def __init__(
        self,
        status: int | None,
        code: str,
        message: str,
        retry_after: float | None = None,
    ):
        super().__init__(f"{status or 'network'} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.status is None or self.status in RETRYABLE_STATUS

    def to_dict(self) -> dict:
        return {"status": self.status, "code": self.code, "message": self.message}


class Transport(Protocol):
    def request(
        self, method: str, path: str, body: dict | None = None, query: dict | None = None
    ) -> dict: ...


class SdkTransport:
    """notion-sdk-py based transport (SDK retries disabled: we retry ourselves)."""

    def __init__(self, token: str, timeout_s: float = 30.0, http_client: Any = None):
        try:
            import notion_client
        except ImportError as exc:
            raise B2NError(
                "missing_dependency",
                "直连模式需要 notion-client",
                'pip install "bill2notion[notion]"，或改用 --mode mcp',
            ) from exc
        self._errors = notion_client.errors
        options: dict[str, Any] = {
            "auth": token,
            "notion_version": NOTION_VERSION,
            "timeout_ms": int(timeout_s * 1000),
            "logger": logging.getLogger("bill2notion.notion_sdk"),
            "retry": False,
        }
        try:
            self._client = notion_client.Client(options, client=http_client)
        except TypeError:  # notion-client < 3 has no retry option
            options.pop("retry")
            self._client = notion_client.Client(options, client=http_client)

    def request(
        self, method: str, path: str, body: dict | None = None, query: dict | None = None
    ) -> dict:
        try:
            return self._client.request(path=path, method=method, query=query, body=body)
        except Exception as exc:
            raise self._convert(exc) from exc

    def _convert(self, exc: Exception) -> NotionError:
        status = getattr(exc, "status", None)
        if isinstance(status, int):
            headers = getattr(exc, "headers", None) or {}
            retry_after = None
            raw = headers.get("retry-after") if hasattr(headers, "get") else None
            if raw:
                try:
                    retry_after = float(raw)
                except ValueError:
                    retry_after = None
            code = getattr(exc, "code", "error")
            code = getattr(code, "value", code)
            return NotionError(status, str(code), str(exc), retry_after)
        return NotionError(None, "network_error", f"{type(exc).__name__}: {exc}")


class RateLimiter:
    """Thread-safe limiter spacing requests ``1/rate`` seconds apart."""

    def __init__(
        self,
        rate: float = DEFAULT_RATE,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def acquire(self) -> None:
        if not self.interval:
            return
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + self.interval
        if slot > now:
            self._sleep(slot - now)


class NotionClient:
    def __init__(
        self,
        transport: Transport,
        *,
        rate: float = DEFAULT_RATE,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base: float = 1.0,
        backoff_cap: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.transport = transport
        self.limiter = RateLimiter(rate, clock=clock, sleep=sleep)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self._sleep = sleep

    @classmethod
    def from_token(cls, token: str, **kwargs: Any) -> NotionClient:
        return cls(SdkTransport(token), **kwargs)

    # ------------------------------------------------------------------
    def request(
        self, method: str, path: str, body: dict | None = None, query: dict | None = None
    ) -> dict:
        attempt = 0
        while True:
            self.limiter.acquire()
            try:
                return self.transport.request(method, path, body=body, query=query)
            except NotionError as err:
                if not err.retryable or attempt >= self.max_retries:
                    raise
                delay = self._delay(err, attempt)
                attempt += 1
                log.warning(
                    "Notion %s %s -> %s; retry %d in %.1fs",
                    method,
                    path,
                    err.status,
                    attempt,
                    delay,
                )
                self._sleep(delay)

    def _delay(self, err: NotionError, attempt: int) -> float:
        if err.retry_after is not None:
            return max(err.retry_after, 0.0)
        delay = min(self.backoff_cap, self.backoff_base * (2**attempt))
        return delay * (0.5 + random.random() / 2)

    # ------------------------------------------------------------------
    def me(self) -> dict:
        return self.request("GET", "users/me")

    def search_data_sources(self, query: str) -> list[dict]:
        results: list[dict] = []
        cursor = None
        while True:
            body: dict[str, Any] = {
                "query": query,
                "filter": {"property": "object", "value": "data_source"},
                "page_size": 100,
            }
            if cursor:
                body["start_cursor"] = cursor
            page = self.request("POST", "search", body=body)
            results.extend(page.get("results") or [])
            if not page.get("has_more"):
                return results
            cursor = page.get("next_cursor")

    def retrieve_database(self, database_id: str) -> dict:
        return self.request("GET", f"databases/{database_id}")

    def update_database(self, database_id: str, **body: Any) -> dict:
        return self.request("PATCH", f"databases/{database_id}", body=body)

    def retrieve_data_source(self, data_source_id: str) -> dict:
        return self.request("GET", f"data_sources/{data_source_id}")

    def update_data_source(self, data_source_id: str, **body: Any) -> dict:
        return self.request("PATCH", f"data_sources/{data_source_id}", body=body)

    def create_database(
        self,
        *,
        parent_page_id: str,
        title: str,
        description: str,
        properties: dict,
        icon: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "parent": {"type": "page_id", "page_id": parent_page_id},
            "title": [{"type": "text", "text": {"content": title}}],
            "description": [{"type": "text", "text": {"content": description}}],
            "initial_data_source": {"properties": properties},
        }
        if icon:
            body["icon"] = {"type": "emoji", "emoji": icon}
        return self.request("POST", "databases", body=body)

    def query(
        self,
        data_source_id: str,
        *,
        filter: dict | None = None,
        filter_properties: list[str] | None = None,
        sorts: list[dict] | None = None,
    ) -> Iterator[dict]:
        cursor = None
        query = {"filter_properties": filter_properties} if filter_properties else None
        while True:
            body: dict[str, Any] = {"page_size": 100}
            if filter:
                body["filter"] = filter
            if sorts:
                body["sorts"] = sorts
            if cursor:
                body["start_cursor"] = cursor
            page = self.request(
                "POST", f"data_sources/{data_source_id}/query", body=body, query=query
            )
            yield from page.get("results") or []
            if not page.get("has_more"):
                return
            cursor = page.get("next_cursor")

    def create_page(self, data_source_id: str, properties: dict) -> dict:
        return self.request(
            "POST",
            "pages",
            body={
                "parent": {"type": "data_source_id", "data_source_id": data_source_id},
                "properties": properties,
            },
        )

    def update_page(
        self, page_id: str, *, properties: dict | None = None, in_trash: bool | None = None
    ) -> dict:
        body: dict[str, Any] = {}
        if properties is not None:
            body["properties"] = properties
        if in_trash is not None:
            body["in_trash"] = in_trash
        return self.request("PATCH", f"pages/{page_id}", body=body)


# ---------------------------------------------------------------------------
# Reading property values back from page objects
# ---------------------------------------------------------------------------


def plain_text(items: list[dict] | None) -> str:
    return "".join(
        i.get("plain_text") or (i.get("text") or {}).get("content", "") for i in items or []
    )


def property_value(prop: dict | None) -> Any:
    """Simplify a page property value to str / number / list / bool / None."""
    if not prop:
        return None
    kind = prop.get("type")
    if kind is None:  # values we wrote ourselves in the fake (no "type" key)
        kind = next(
            (
                k
                for k in (
                    "title",
                    "rich_text",
                    "select",
                    "multi_select",
                    "number",
                    "date",
                    "checkbox",
                )
                if k in prop
            ),
            None,
        )
    value = prop.get(kind)
    if kind in ("title", "rich_text"):
        return plain_text(value)
    if kind == "select":
        return (value or {}).get("name")
    if kind == "multi_select":
        return [v.get("name") for v in value or []]
    if kind == "date":
        return (value or {}).get("start")
    return value


def page_values(page: dict) -> dict[str, Any]:
    return {name: property_value(prop) for name, prop in (page.get("properties") or {}).items()}


def notion_id(text: str) -> str:
    """Extract a 32-hex Notion id from an id, dashed UUID or notion.so URL."""
    import re

    cleaned = text.strip().split("?")[0].rstrip("/")
    matches = re.findall(
        r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}", cleaned
    )
    if not matches:
        raise B2NError(
            "bad_notion_id", "无法从输入中识别 Notion 页面/数据库 ID", "请粘贴页面链接或 32 位 ID"
        )
    raw = matches[-1].replace("-", "").lower()
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"
