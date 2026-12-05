"""Standard transaction model shared by every stage of the pipeline.

Every platform adapter produces :class:`Transaction` objects; cleaning, dedup,
classification and the sinks only ever see this structure. Amounts are kept as
``Decimal`` internally and serialised as positive two-decimal strings.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any

SCHEMA_VERSION = 1
CENT = Decimal("0.01")


class Platform(str, Enum):
    WECHATPAY = "wechatpay"
    ALIPAY = "alipay"


class Direction(str, Enum):
    EXPENSE = "expense"
    INCOME = "income"
    NEUTRAL = "neutral"


# Labels used in the Notion "Transaction Type" select.
DIRECTION_LABELS = {
    Direction.EXPENSE.value: "支出",
    Direction.INCOME.value: "收入",
    Direction.NEUTRAL.value: "不计收支",
}

PLATFORM_LABELS = {
    Platform.WECHATPAY.value: "WeChatPay",
    Platform.ALIPAY.value: "Alipay",
}


class Flag(str, Enum):
    """Cleaning / review markers stored in ``Transaction.flags``."""

    CLOSED = "closed"
    REFUND = "refund"
    REFUNDED = "refunded"
    INTERNAL_TRANSFER = "internal_transfer"
    CREDIT_REPAYMENT = "credit_repayment"
    P2P_TRANSFER = "p2p_transfer"
    PENDING = "pending"
    NEEDS_REVIEW = "needs_review"


ALL_FLAGS = [f.value for f in Flag]


def make_key(platform: str, transaction_id: str) -> str:
    return f"{platform}:{transaction_id.strip()}"


def format_amount(value: Decimal) -> str:
    return str(value.quantize(CENT))


@dataclass
class Transaction:
    platform: str
    transaction_id: str
    occurred_at: str
    direction: str
    amount: Decimal
    title: str = ""
    counterparty: str = ""
    merchant_order_id: str | None = None
    currency: str = "CNY"
    merchant: str | None = None
    category: str | None = None
    platform_category: str = ""
    payment_method: str = ""
    status: str = ""
    remarks: str = ""
    flags: list[str] = field(default_factory=list)
    linked_key: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    # Bookkeeping that is not part of the public schema: which rule classified
    # this row ("user" / "agent" / "builtin" / "platform" / "cleaning" / "model").
    classified_by: str | None = None
    # [field, match, pattern] of the user/agent/builtin rule that matched, for Hits.
    matched_rule: list[str] | None = None

    @property
    def key(self) -> str:
        return make_key(self.platform, self.transaction_id)

    @property
    def date(self) -> str:
        return self.occurred_at[:10]

    def add_flag(self, flag: str | Flag) -> None:
        value = flag.value if isinstance(flag, Flag) else flag
        if value not in self.flags:
            self.flags.append(value)

    def has_flag(self, flag: str | Flag) -> bool:
        value = flag.value if isinstance(flag, Flag) else flag
        return value in self.flags

    def display_title(self) -> str:
        """Title for the Notion page: the product text, else who was paid."""
        return self.title or self.counterparty or self.platform_category or self.transaction_id

    def to_dict(self, *, include_raw: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "platform": self.platform,
            "transaction_id": self.transaction_id,
            "merchant_order_id": self.merchant_order_id,
            "occurred_at": self.occurred_at,
            "direction": self.direction,
            "amount": format_amount(self.amount),
            "currency": self.currency,
            "title": self.title,
            "counterparty": self.counterparty,
            "merchant": self.merchant,
            "category": self.category,
            "platform_category": self.platform_category,
            "payment_method": self.payment_method,
            "status": self.status,
            "remarks": self.remarks,
            "flags": list(self.flags),
            "linked_key": self.linked_key,
        }
        if self.classified_by is not None:
            data["classified_by"] = self.classified_by
        if self.matched_rule is not None:
            data["matched_rule"] = list(self.matched_rule)
        if include_raw:
            data["raw"] = dict(self.raw)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transaction:
        return cls(
            platform=data["platform"],
            transaction_id=data["transaction_id"],
            occurred_at=data["occurred_at"],
            direction=data["direction"],
            amount=Decimal(str(data["amount"])),
            title=data.get("title") or "",
            counterparty=data.get("counterparty") or "",
            merchant_order_id=data.get("merchant_order_id"),
            currency=data.get("currency") or "CNY",
            merchant=data.get("merchant"),
            category=data.get("category"),
            platform_category=data.get("platform_category") or "",
            payment_method=data.get("payment_method") or "",
            status=data.get("status") or "",
            remarks=data.get("remarks") or "",
            flags=list(data.get("flags") or []),
            linked_key=data.get("linked_key"),
            raw=dict(data.get("raw") or {}),
            classified_by=data.get("classified_by"),
            matched_rule=list(data["matched_rule"]) if data.get("matched_rule") else None,
        )


@dataclass
class UnknownMerchant:
    """One counterparty no rule could classify: the only thing a model sees."""

    counterparty: str
    sample_titles: list[str]
    count: int
    total_amount: Decimal
    direction: str
    platform_categories: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "counterparty": self.counterparty,
            "sample_titles": list(self.sample_titles),
            "count": self.count,
            "total_amount": format_amount(self.total_amount),
            "direction": self.direction,
            "platform_categories": list(self.platform_categories),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnknownMerchant:
        return cls(
            counterparty=data["counterparty"],
            sample_titles=list(data.get("sample_titles") or []),
            count=int(data.get("count") or 0),
            total_amount=Decimal(str(data.get("total_amount") or "0")),
            direction=data.get("direction") or Direction.EXPENSE.value,
            platform_categories=list(data.get("platform_categories") or []),
        )


@dataclass
class SourceInfo:
    file: str
    platform: str
    period: tuple[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "platform": self.platform,
            "period": list(self.period) if self.period else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceInfo:
        period = data.get("period")
        return cls(
            file=data["file"], platform=data["platform"], period=tuple(period) if period else None
        )


@dataclass
class ParseResult:
    source: SourceInfo
    transactions: list[Transaction] = field(default_factory=list)
    unknown_merchants: list[UnknownMerchant] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    categories: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    skipped: list[Transaction] = field(default_factory=list)
    # key -> Notion page id, for rows whose pending status changed since last import
    updates: dict[str, str] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def to_dict(self, *, include_transactions: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "source": self.source.to_dict(),
            "stats": dict(self.stats),
            "categories": list(self.categories),
            "unknown_merchants": [m.to_dict() for m in self.unknown_merchants],
            "warnings": list(self.warnings),
        }
        if include_transactions:
            data["transactions"] = [t.to_dict() for t in self.transactions]
            data["duplicates"] = list(self.duplicates)
            data["skipped"] = [t.to_dict() for t in self.skipped]
            data["updates"] = dict(self.updates)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ParseResult:
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version: {data.get('schema_version')}")
        return cls(
            source=SourceInfo.from_dict(data["source"]),
            transactions=[Transaction.from_dict(t) for t in data.get("transactions") or []],
            unknown_merchants=[
                UnknownMerchant.from_dict(m) for m in data.get("unknown_merchants") or []
            ],
            warnings=list(data.get("warnings") or []),
            stats=dict(data.get("stats") or {}),
            categories=list(data.get("categories") or []),
            duplicates=list(data.get("duplicates") or []),
            skipped=[Transaction.from_dict(t) for t in data.get("skipped") or []],
            updates=dict(data.get("updates") or {}),
        )

    def dumps(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# JSON Schema (draft 2020-12). Exported to schema/transaction.schema.json; a test
# keeps the file in sync with this definition.
# ---------------------------------------------------------------------------

_NULLABLE_STRING = {"type": ["string", "null"]}

TRANSACTION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "key",
        "platform",
        "transaction_id",
        "occurred_at",
        "direction",
        "amount",
        "currency",
        "title",
        "counterparty",
        "platform_category",
        "payment_method",
        "status",
        "remarks",
        "flags",
    ],
    "properties": {
        "key": {
            "type": "string",
            "pattern": "^[a-z]+:.+$",
            "description": "<platform>:<transaction_id>, globally unique",
        },
        "platform": {"enum": [p.value for p in Platform]},
        "transaction_id": {"type": "string", "minLength": 1},
        "merchant_order_id": _NULLABLE_STRING,
        "occurred_at": {
            "type": "string",
            "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$",
            "description": "ISO 8601 with explicit offset, e.g. 2024-08-13T12:34:56+08:00",
        },
        "direction": {"enum": [d.value for d in Direction]},
        "amount": {
            "type": "string",
            "pattern": r"^\d+\.\d{2}$",
            "description": "positive decimal string",
        },
        "currency": {"type": "string"},
        "title": {"type": "string"},
        "counterparty": {"type": "string"},
        "merchant": _NULLABLE_STRING,
        "category": _NULLABLE_STRING,
        "platform_category": {"type": "string"},
        "payment_method": {"type": "string"},
        "status": {"type": "string"},
        "remarks": {"type": "string"},
        "flags": {"type": "array", "items": {"enum": ALL_FLAGS}, "uniqueItems": True},
        "linked_key": _NULLABLE_STRING,
        "classified_by": _NULLABLE_STRING,
        "matched_rule": {
            "type": ["array", "null"],
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 3,
        },
        "raw": {"type": "object"},
    },
    "additionalProperties": False,
}

UNKNOWN_MERCHANT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["counterparty", "sample_titles", "count", "total_amount"],
    "properties": {
        "counterparty": {"type": "string"},
        "sample_titles": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        "count": {"type": "integer", "minimum": 1},
        "total_amount": {"type": "string", "pattern": r"^\d+\.\d{2}$"},
        "direction": {"enum": [d.value for d in Direction]},
        "platform_categories": {"type": "array", "items": {"type": "string"}},
    },
    "additionalProperties": False,
}


def json_schema() -> dict[str, Any]:
    """The published schema: a ParseResult document with Transaction in $defs."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/tsinglinrain/WeChatPay_to_Notion/schema/transaction.schema.json",
        "title": "Bill2Notion ParseResult",
        "type": "object",
        "required": ["schema_version", "source", "stats", "unknown_merchants", "warnings"],
        "properties": {
            "schema_version": {"const": SCHEMA_VERSION},
            "source": {
                "type": "object",
                "required": ["file", "platform"],
                "properties": {
                    "file": {"type": "string"},
                    "platform": {"enum": [p.value for p in Platform]},
                    "period": {
                        "type": ["array", "null"],
                        "items": {"type": "string", "format": "date"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                },
            },
            "stats": {"type": "object", "additionalProperties": {"type": "integer"}},
            "categories": {"type": "array", "items": {"type": "string"}},
            "transactions": {"type": "array", "items": {"$ref": "#/$defs/Transaction"}},
            "skipped": {"type": "array", "items": {"$ref": "#/$defs/Transaction"}},
            "duplicates": {"type": "array", "items": {"type": "string"}},
            "updates": {"type": "object", "additionalProperties": {"type": "string"}},
            "unknown_merchants": {"type": "array", "items": {"$ref": "#/$defs/UnknownMerchant"}},
            "warnings": {"type": "array", "items": {"type": "string"}},
        },
        "$defs": {
            "Transaction": TRANSACTION_JSON_SCHEMA,
            "UnknownMerchant": UNKNOWN_MERCHANT_JSON_SCHEMA,
        },
    }


def json_schema_text() -> str:
    return json.dumps(json_schema(), ensure_ascii=False, indent=2) + "\n"
