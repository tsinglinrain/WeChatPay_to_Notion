"""Build Notion API page properties from a Transaction (direct mode).

Dates are sent as ``{"start": "2024-08-13T12:34:56+08:00"}`` **without**
``time_zone``: the Notion API only accepts ``time_zone`` together with an
offset-less time, and the explicit offset is what keeps the bill time intact.
"""

from __future__ import annotations

from bill2notion.models import DIRECTION_LABELS, PLATFORM_LABELS, Transaction, format_amount
from bill2notion.notion.schema import FieldMap, FieldSpec, bill_fields

RICH_TEXT_LIMIT = 2000
SELECT_LIMIT = 100


def select_name(value: str) -> str:
    """Notion select options may not contain commas and are capped at 100 chars."""
    return value.replace(",", "，").strip()[:SELECT_LIMIT]


def rich_text(value: str | None) -> list[dict]:
    if not value:
        return []
    return [{"text": {"content": value[:RICH_TEXT_LIMIT]}}]


def date_value(occurred_at: str) -> dict:
    return {"start": occurred_at}


def logical_values(tx: Transaction, batch: str | None) -> dict[str, object]:
    """The value of every bills-database field, keyed by logical name."""
    return {
        "title": tx.display_title(),
        "amount": float(format_amount(tx.amount)),
        "direction": DIRECTION_LABELS[tx.direction],
        "category": tx.category,
        "occurred_at": tx.occurred_at,
        "platform": PLATFORM_LABELS.get(tx.platform, tx.platform),
        "counterparty": tx.counterparty,
        "remarks": tx.remarks,
        "transaction_id": tx.transaction_id,
        "merchant_order_id": tx.merchant_order_id or "",
        "payment_method": tx.payment_method,
        "merchant": tx.merchant or "",
        "flags": list(tx.flags),
        "platform_category": tx.platform_category,
        "status": tx.status,
        "key": tx.key,
        "linked_key": tx.linked_key or "",
        "batch": batch or "",
    }


def _api_value(spec: FieldSpec, value: object) -> dict | None:
    if spec.type == "title":
        return {"title": rich_text(str(value or ""))}
    if spec.type == "rich_text":
        return {"rich_text": rich_text(str(value or ""))}
    if spec.type == "number":
        return {"number": value}
    if spec.type == "date":
        return {"date": date_value(str(value))}
    if spec.type == "select":
        return {"select": {"name": select_name(str(value))}} if value else None
    if spec.type == "multi_select":
        return {"multi_select": [{"name": select_name(v)} for v in value or []]}
    return None  # pragma: no cover


def build_page_properties(
    tx: Transaction,
    *,
    batch: str | None = None,
    field_map: FieldMap | None = None,
    available: set[str] | None = None,
    only: set[str] | None = None,
) -> dict:
    """Notion ``properties`` for one bill row.

    ``available`` limits output to properties that exist in the database (an
    adopted template may lack some); ``only`` limits it to some logical fields
    (used when updating a row).
    """
    field_map = field_map or FieldMap()
    values = logical_values(tx, batch)
    properties: dict[str, dict] = {}
    for spec in bill_fields():
        if only is not None and spec.logical not in only:
            continue
        name = field_map.name(spec)
        if available is not None and name not in available:
            continue
        value = _api_value(spec, values[spec.logical])
        if value is not None:
            properties[name] = value
    return properties
