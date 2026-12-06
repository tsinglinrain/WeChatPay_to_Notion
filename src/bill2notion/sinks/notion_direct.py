"""Stage 7 (direct mode) — write to Notion through the API.

* concurrency 3 behind a shared 3 req/s limiter, retries in NotionClient;
* failures are never silently skipped: they go to ``failed.jsonl`` and the
  report; since writes are idempotent (dedup by Import Key right before
  writing) re-running the same command resumes where it stopped;
* every row carries an Import Batch id so a whole import can be rolled back.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from bill2notion.models import DIRECTION_LABELS, Flag, Transaction, make_key
from bill2notion.notion.client import NotionClient, NotionError, page_values
from bill2notion.notion.properties import build_page_properties
from bill2notion.notion.schema import FieldMap, bill_fields, field_by_logical
from bill2notion.pipeline.dedup import ExistingRow, platform_from_label
from bill2notion.pipeline.normalize import CHINA_TZ

log = logging.getLogger("bill2notion.push")
DEFAULT_CONCURRENCY = 3
UPDATE_FIELDS = {"status", "flags", "linked_key"}


def make_batch_id(platform: str, now: datetime | None = None) -> str:
    now = now or datetime.now(CHINA_TZ)
    return f"{now:%Y-%m-%dT%H:%M} {platform}"


@dataclass
class PushReport:
    batch: str
    created: int = 0
    updated: int = 0
    skipped_existing: int = 0
    failed: list[dict] = field(default_factory=list)
    failed_file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch": self.batch,
            "created": self.created,
            "updated": self.updated,
            "skipped_existing": self.skipped_existing,
            "failed": len(self.failed),
            "failed_file": self.failed_file,
            "failures": self.failed[:20],
        }


class BillsDataSource:
    """The bills data source: its schema and field names as they exist in Notion."""

    def __init__(
        self, client: NotionClient, data_source_id: str, field_map: FieldMap | None = None
    ):
        self.client = client
        self.id = data_source_id
        self.field_map = field_map or FieldMap()
        self._schema: dict[str, dict] | None = None

    @property
    def schema(self) -> dict[str, dict]:
        if self._schema is None:
            self._schema = self.client.retrieve_data_source(self.id).get("properties") or {}
        return self._schema

    def refresh(self) -> None:
        self._schema = None

    def name(self, logical: str) -> str:
        return self.field_map.name(field_by_logical(bill_fields(), logical))

    def has(self, logical: str) -> bool:
        return self.name(logical) in self.schema

    def property_id(self, logical: str) -> str | None:
        prop = self.schema.get(self.name(logical))
        return prop.get("id") if prop else None

    def select_options(self, logical: str) -> list[str]:
        prop = self.schema.get(self.name(logical)) or {}
        kind = prop.get("type") or "select"
        return [o["name"] for o in (prop.get(kind) or {}).get("options") or []]

    # ------------------------------------------------------------------
    def existing_rows(self, period: tuple[str, str] | None) -> dict[str, ExistingRow]:
        """Rows already in the ledger for the bill period (±1 day), keyed by Import Key."""
        wanted = [
            lg
            for lg in ("key", "platform", "transaction_id", "status", "flags", "category")
            if self.has(lg)
        ]
        ids = [pid for pid in (self.property_id(lg) for lg in wanted) if pid]
        query_filter = None
        if period and self.has("occurred_at"):
            start = date.fromisoformat(period[0]) - timedelta(days=1)
            end = date.fromisoformat(period[1]) + timedelta(days=1)
            date_name = self.name("occurred_at")
            query_filter = {
                "and": [
                    {"property": date_name, "date": {"on_or_after": start.isoformat()}},
                    {"property": date_name, "date": {"on_or_before": end.isoformat()}},
                ]
            }
        rows: dict[str, ExistingRow] = {}
        for page in self.client.query(self.id, filter=query_filter, filter_properties=ids or None):
            values = page_values(page)
            key = values.get(self.name("key")) if self.has("key") else None
            if not key:
                platform = platform_from_label(values.get(self.name("platform")) or "")
                txid = values.get(self.name("transaction_id"))
                if not (platform and txid):
                    continue
                key = make_key(platform, txid)
            status = values.get(self.name("status")) if self.has("status") else None
            flags = values.get(self.name("flags")) if self.has("flags") else None
            category = values.get(self.name("category")) if self.has("category") else None
            rows[key] = ExistingRow(
                key=key,
                page_id=page.get("id"),
                status=status,
                flags=list(flags) if isinstance(flags, list) else None,
                category=category,
            )
        return rows

    def recent_transactions(self, since: date) -> list[Transaction]:
        """Ledger rows dated ``since`` or later, as they are in Notion now (for learn)."""
        wanted = (
            "title",
            "direction",
            "category",
            "occurred_at",
            "platform",
            "counterparty",
            "merchant",
            "flags",
            "platform_category",
            "transaction_id",
            "key",
            "amount",
        )
        ids = [pid for pid in (self.property_id(lg) for lg in wanted if self.has(lg)) if pid]
        query_filter = None
        if self.has("occurred_at"):
            query_filter = {
                "property": self.name("occurred_at"),
                "date": {"on_or_after": since.isoformat()},
            }
        directions = {label: code for code, label in DIRECTION_LABELS.items()}
        result: list[Transaction] = []
        for page in self.client.query(self.id, filter=query_filter, filter_properties=ids or None):
            values = page_values(page)

            def get(logical: str, values: dict = values) -> Any:
                return values.get(self.name(logical)) if self.has(logical) else None

            platform = platform_from_label(get("platform") or "") or ""
            try:
                amount = Decimal(str(get("amount") or 0))
            except InvalidOperation:
                amount = Decimal("0")
            flags = get("flags")
            result.append(
                Transaction(
                    platform=platform,
                    transaction_id=get("transaction_id") or get("key") or page.get("id") or "",
                    occurred_at=get("occurred_at") or "",
                    direction=directions.get(get("direction") or "", "expense"),
                    amount=amount,
                    title=get("title") or "",
                    counterparty=(get("counterparty") or "").strip(),
                    merchant=get("merchant") or None,
                    category=get("category") or None,
                    platform_category=get("platform_category") or "",
                    flags=list(flags) if isinstance(flags, list) else [],
                )
            )
        return result


class DirectWriter:
    def __init__(self, bills: BillsDataSource, *, concurrency: int = DEFAULT_CONCURRENCY):
        self.bills = bills
        self.concurrency = concurrency

    def _properties(self, tx: Transaction, batch: str | None, only: set[str] | None = None) -> dict:
        return build_page_properties(
            tx,
            batch=batch,
            field_map=self.bills.field_map,
            available=set(self.bills.schema),
            only=only,
        )

    def _update_properties(self, tx: Transaction, row: ExistingRow) -> dict:
        """Status, Flags and Linked for a row whose status changed.

        What the user did in Notion wins: a category they set is never touched,
        and a needs_review flag they removed is not put back. A row that is
        still uncategorised gets the category the rules give now.
        """
        fields = set(UPDATE_FIELDS)
        flags = list(tx.flags)
        review = Flag.NEEDS_REVIEW.value
        if review in flags and row.flags is not None and review not in row.flags:
            flags.remove(review)
        if tx.category and not row.category and self.bills.has("category"):
            fields.add("category")
        return self._properties(replace(tx, flags=flags), None, fields)

    def write(
        self,
        transactions: list[Transaction],
        *,
        batch: str,
        updates: dict[str, str] | None = None,
        period: tuple[str, str] | None = None,
        failed_path: Path | None = None,
    ) -> PushReport:
        report = PushReport(batch=batch)
        # Fresh dedup right before writing: makes re-runs resume, never duplicate.
        existing = self.bills.existing_rows(period)
        updates = dict(updates or {})
        creates: list[Transaction] = []
        to_update: list[tuple[Transaction, ExistingRow, str]] = []
        for tx in transactions:
            row = existing.get(tx.key)
            if row is None:
                creates.append(tx)
            elif tx.key in updates or (
                row.status is not None and row.status != tx.status and row.page_id
            ):
                to_update.append((tx, row, updates.get(tx.key) or row.page_id))
            else:
                report.skipped_existing += 1

        def create(tx: Transaction) -> tuple[Transaction, str, NotionError | None]:
            try:
                self.bills.client.create_page(self.bills.id, self._properties(tx, batch))
                return tx, "create", None
            except NotionError as err:
                return tx, "create", err

        def update(
            item: tuple[Transaction, ExistingRow, str],
        ) -> tuple[Transaction, str, NotionError | None]:
            tx, row, page_id = item
            try:
                self.bills.client.update_page(page_id, properties=self._update_properties(tx, row))
                return tx, "update", None
            except NotionError as err:
                return tx, "update", err

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            results = list(pool.map(create, creates)) + list(pool.map(update, to_update))

        for tx, action, err in results:
            if err is None:
                if action == "create":
                    report.created += 1
                else:
                    report.updated += 1
            else:
                report.failed.append({"key": tx.key, "action": action, **err.to_dict()})

        if failed_path is not None:
            if report.failed:
                failed_path.parent.mkdir(parents=True, exist_ok=True)
                with failed_path.open("w", encoding="utf-8") as fh:
                    for item in report.failed:
                        fh.write(json.dumps(item, ensure_ascii=False) + "\n")
                report.failed_file = str(failed_path)
            elif failed_path.exists():
                failed_path.unlink()
        return report

    # ------------------------------------------------------------------
    def batch_pages(self, batch: str) -> list[dict]:
        if not self.bills.has("batch"):
            return []
        query_filter = {"property": self.bills.name("batch"), "rich_text": {"equals": batch}}
        return list(self.bills.client.query(self.bills.id, filter=query_filter))

    def rollback(self, batch: str, *, dry_run: bool = False) -> dict[str, Any]:
        pages = self.batch_pages(batch)
        trashed, failed = 0, []
        if not dry_run:
            for page in pages:
                try:
                    self.bills.client.update_page(page["id"], in_trash=True)
                    trashed += 1
                except NotionError as err:
                    failed.append({"page_id": page["id"], **err.to_dict()})
        return {
            "batch": batch,
            "found": len(pages),
            "trashed": trashed,
            "failed": failed,
            "dry_run": dry_run,
            "page_ids": [p["id"] for p in pages][:200],
        }
