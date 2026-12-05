"""Field definitions for the two Notion databases, and generators for

* the Notion API property schema (``databases.create`` / ``data_sources.update``),
* the SQL DDL accepted by the official Notion MCP ``notion-create-database`` tool.

Existing field names of the original template are kept unchanged so that old
databases can be adopted; new fields are appended at the end.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bill2notion.categories import Categories
from bill2notion.models import ALL_FLAGS, DIRECTION_LABELS, PLATFORM_LABELS

BILLS_MARKER = "bill2notion:bills:v1"
RULES_MARKER = "bill2notion:rules:v1"
BILLS_TITLE = "Bill2Notion · 账单"
RULES_TITLE = "Bill2Notion · 商户规则"
BILLS_DESCRIPTION = f"{BILLS_MARKER} — 由 Bill2Notion 导入的微信/支付宝账单，请勿删除此标记"
RULES_DESCRIPTION = f"{RULES_MARKER} — Bill2Notion 商户规则：交易对方/商品说明 → 商户与分类"

# Rules database option labels (Chinese, as the user sees them) and their internal codes.
MATCH_LABELS = {"exact": "精确", "contains": "包含", "regex": "正则"}
FIELD_LABELS = {"counterparty": "交易对方", "title": "商品说明"}
SOURCE_LABELS = {"user": "用户", "agent": "agent", "builtin": "内置"}

_KIND_COLORS = {"expense": "orange", "income": "green", "neutral": "gray"}
_DIRECTION_COLORS = {"支出": "red", "收入": "green", "不计收支": "gray"}
_FLAG_COLORS = {
    "closed": "gray",
    "refund": "green",
    "refunded": "yellow",
    "internal_transfer": "gray",
    "credit_repayment": "brown",
    "p2p_transfer": "blue",
    "pending": "purple",
    "needs_review": "red",
}


@dataclass(frozen=True)
class FieldSpec:
    logical: str
    name: str
    type: str  # title | number | select | multi_select | date | rich_text | checkbox
    options: tuple[tuple[str, str], ...] = ()  # (name, color)
    number_format: str | None = None
    description: str = ""


@dataclass
class FieldMap:
    """Logical field -> actual property name, for databases whose fields were renamed."""

    overrides: dict[str, str] = field(default_factory=dict)

    def name(self, spec: FieldSpec) -> str:
        return self.overrides.get(spec.logical, spec.name)


def _options(names, colors) -> tuple[tuple[str, str], ...]:
    return tuple((n, colors.get(n, "default")) for n in names)


def bill_fields(categories: Categories | None = None) -> list[FieldSpec]:
    categories = categories or Categories.preset()
    category_options = tuple(
        (name, _KIND_COLORS.get(categories.kind(name) or "", "default")) for name in categories
    )
    return [
        FieldSpec("title", "Name", "title", description="商品说明"),
        FieldSpec("amount", "Price", "number", number_format="yuan", description="金额"),
        FieldSpec(
            "direction",
            "Transaction Type",
            "select",
            _options(DIRECTION_LABELS.values(), _DIRECTION_COLORS),
            description="收/支",
        ),
        FieldSpec("category", "Category", "select", category_options, description="分类"),
        FieldSpec("occurred_at", "Date", "date", description="交易时间（+08:00）"),
        FieldSpec(
            "platform",
            "From",
            "select",
            _options(PLATFORM_LABELS.values(), {"WeChatPay": "green", "Alipay": "blue"}),
            description="来源平台",
        ),
        FieldSpec("counterparty", "Counterparty", "rich_text", description="交易对方"),
        FieldSpec("remarks", "Remarks", "rich_text", description="备注"),
        FieldSpec("transaction_id", "Transaction Number", "rich_text", description="交易单号"),
        FieldSpec(
            "merchant_order_id", "Merchant Tracking Number", "rich_text", description="商户单号"
        ),
        FieldSpec("payment_method", "Payment Method", "select", description="收/付款方式"),
        FieldSpec("merchant", "Merchant", "rich_text", description="归一后的商户名"),
        FieldSpec(
            "flags",
            "Flags",
            "multi_select",
            _options(ALL_FLAGS, _FLAG_COLORS),
            description="清洗标记",
        ),
        FieldSpec("platform_category", "Platform Category", "select", description="平台原始分类"),
        FieldSpec("status", "Status", "rich_text", description="平台交易状态"),
        FieldSpec("key", "Import Key", "rich_text", description="去重键 <platform>:<交易单号>"),
        FieldSpec("linked_key", "Linked", "rich_text", description="退款对应的原交易 Import Key"),
        FieldSpec("batch", "Import Batch", "rich_text", description="导入批次，用于整批回滚"),
    ]


def rule_fields(categories: Categories | None = None) -> list[FieldSpec]:
    categories = categories or Categories.preset()
    category_options = tuple(
        (name, _KIND_COLORS.get(categories.kind(name) or "", "default")) for name in categories
    )
    return [
        FieldSpec("pattern", "Pattern", "title", description="匹配文本"),
        FieldSpec(
            "match",
            "Match",
            "select",
            _options(MATCH_LABELS.values(), {"精确": "blue", "包含": "green", "正则": "purple"}),
        ),
        FieldSpec(
            "field",
            "Field",
            "select",
            _options(FIELD_LABELS.values(), {"交易对方": "blue", "商品说明": "yellow"}),
        ),
        FieldSpec("merchant", "Merchant", "rich_text"),
        FieldSpec("category", "Category", "select", category_options),
        FieldSpec(
            "source",
            "Source",
            "select",
            _options(SOURCE_LABELS.values(), {"用户": "red", "agent": "purple", "内置": "gray"}),
        ),
        FieldSpec("hits", "Hits", "number", number_format="number"),
        FieldSpec("enabled", "Enabled", "checkbox"),
    ]


def field_by_logical(fields: list[FieldSpec], logical: str) -> FieldSpec:
    for spec in fields:
        if spec.logical == logical:
            return spec
    raise KeyError(logical)


# ---------------------------------------------------------------------------
# Notion API property schema
# ---------------------------------------------------------------------------


def api_property(spec: FieldSpec) -> dict:
    if spec.type == "number":
        return {"number": {"format": spec.number_format or "number"}}
    if spec.type in ("select", "multi_select"):
        return {spec.type: {"options": [{"name": n, "color": c} for n, c in spec.options]}}
    return {spec.type: {}}


def api_properties(fields: list[FieldSpec], field_map: FieldMap | None = None) -> dict:
    field_map = field_map or FieldMap()
    return {field_map.name(spec): api_property(spec) for spec in fields}


# ---------------------------------------------------------------------------
# SQL DDL for the official Notion MCP
# ---------------------------------------------------------------------------


def _quote_option(name: str) -> str:
    # The MCP DDL forbids commas inside option names and uses single quotes.
    return "'" + name.replace(",", "，").replace("'", "’") + "'"


def ddl_column(spec: FieldSpec, name: str) -> str:
    column = f'"{name}" '
    if spec.type == "title":
        column += "TITLE"
    elif spec.type == "rich_text":
        column += "RICH_TEXT"
    elif spec.type == "date":
        column += "DATE"
    elif spec.type == "checkbox":
        column += "CHECKBOX"
    elif spec.type == "number":
        column += "NUMBER"
        if spec.number_format and spec.number_format != "number":
            column += f" FORMAT '{spec.number_format}'"
    elif spec.type in ("select", "multi_select"):
        keyword = "SELECT" if spec.type == "select" else "MULTI_SELECT"
        options = ", ".join(f"{_quote_option(n)}:{c}" for n, c in spec.options)
        column += f"{keyword}({options})"
    else:  # pragma: no cover - all types are covered above
        raise ValueError(spec.type)
    if spec.description:
        column += f" COMMENT {_quote_option(spec.description)}"
    return column


def ddl(fields: list[FieldSpec], field_map: FieldMap | None = None) -> str:
    field_map = field_map or FieldMap()
    columns = ",\n  ".join(ddl_column(spec, field_map.name(spec)) for spec in fields)
    return f"CREATE TABLE (\n  {columns}\n)"


def ddl_bundle(categories: Categories | None = None) -> list[dict]:
    """Everything an agent needs to create both databases via the official MCP."""
    return [
        {
            "role": "bills",
            "title": BILLS_TITLE,
            "description": BILLS_DESCRIPTION,
            "schema": ddl(bill_fields(categories)),
        },
        {
            "role": "rules",
            "title": RULES_TITLE,
            "description": RULES_DESCRIPTION,
            "schema": ddl(rule_fields(categories)),
        },
    ]
