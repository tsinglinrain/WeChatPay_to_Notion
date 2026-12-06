"""MCP mode: ready-to-send ``notion-query-data-sources`` arguments.

Before ``b2n parse`` can dedup in MCP mode, the agent has to read the Import
Keys already in the ledger. Rows mode returns at most 100 rows per call and
has no cursor, so the bill's own dates are cut into windows that each hold
at most ``max_rows`` of this bill's rows (filtered by platform), widened by
one day on both sides so rows near midnight are never missed. The agent runs
every query and saves each response as ``existing_NNN.json``.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Any

from bill2notion.models import PLATFORM_LABELS, Transaction
from bill2notion.notion.schema import FieldMap, bill_fields, field_by_logical, rule_fields

TOOL = "notion-query-data-sources"
ROWS_LIMIT = 100
DEFAULT_MAX_ROWS = 80
MARGIN = timedelta(days=1)


def collection_url(data_source_id: str) -> str:
    return (
        data_source_id
        if data_source_id.startswith("collection://")
        else f"collection://{data_source_id}"
    )


def date_windows(days: list[date], max_rows: int = DEFAULT_MAX_ROWS) -> list[tuple[date, date]]:
    """Greedy consecutive windows over the sorted dates, ≤ max_rows rows each."""
    counts = Counter(days)
    windows: list[tuple[date, date]] = []
    start = end = None
    total = 0
    for day in sorted(counts):
        if start is not None and total + counts[day] > max_rows:
            windows.append((start, end))
            start, total = None, 0
        if start is None:
            start = day
        end = day
        total += counts[day]
    if start is not None:
        windows.append((start, end))
    return windows


def _prop(field_map: FieldMap, logical: str) -> str:
    return field_map.name(field_by_logical(bill_fields(), logical))


def existing_queries(
    transactions: list[Transaction],
    platform: str,
    data_source_id: str,
    field_map: FieldMap | None = None,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> list[dict[str, Any]]:
    field_map = field_map or FieldMap()
    days = [date.fromisoformat(t.date) for t in transactions]
    queries = []
    for index, (start, end) in enumerate(date_windows(days, max_rows), start=1):
        queries.append(
            {
                "tool": TOOL,
                "save_as": f"existing_{index:03d}.json",
                "window": [start.isoformat(), end.isoformat()],
                "arguments": {
                    "data": {
                        "mode": "rows",
                        "data_source_url": collection_url(data_source_id),
                        "filter": {
                            "type": "group",
                            "operator": "and",
                            "filters": [
                                {
                                    "type": "property",
                                    "property": _prop(field_map, "platform"),
                                    "propertyType": "select",
                                    "operator": "enum_is",
                                    "value": {"type": "exact", "value": PLATFORM_LABELS[platform]},
                                },
                                {
                                    "type": "property",
                                    "property": _prop(field_map, "occurred_at"),
                                    "propertyType": "date",
                                    "operator": "date_is_within",
                                    "value": {
                                        "type": "exact",
                                        "value": {
                                            "type": "daterange",
                                            "start_date": (start - MARGIN).isoformat(),
                                            "end_date": (end + MARGIN).isoformat(),
                                        },
                                    },
                                },
                            ],
                        },
                        "limit": ROWS_LIMIT,
                        "filter_properties": [
                            _prop(field_map, "key"),
                            _prop(field_map, "status"),
                            _prop(field_map, "transaction_id"),
                        ],
                    }
                },
            }
        )
    return queries


def rules_query(data_source_id: str) -> dict[str, Any]:
    return {
        "tool": TOOL,
        "save_as": "rules.json",
        "arguments": {
            "data": {
                "mode": "rows",
                "data_source_url": collection_url(data_source_id),
                "filter": {
                    "type": "group",
                    "operator": "and",
                    "filters": [
                        {
                            "type": "property",
                            "property": "Source",
                            "propertyType": "select",
                            "operator": "enum_is_not",
                            "value": {"type": "exact", "value": "内置"},
                        }
                    ],
                },
                "limit": ROWS_LIMIT,
                "filter_properties": [spec.name for spec in rule_fields()],
            }
        },
    }
