"""Run stages 1–6 on one bill file and build a ParseResult (all offline)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from bill2notion.adapters import get_adapter
from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.ingest import load_bill
from bill2notion.models import Flag, ParseResult, SourceInfo, Transaction
from bill2notion.pipeline.classify import RuleSet, classify, unknown_merchants
from bill2notion.pipeline.clean import CleaningRules, clean
from bill2notion.pipeline.dedup import ExistingRow, dedup


@dataclass
class ParseOptions:
    password: str | None = None
    # Known rows, or a callable taking the bill period (direct mode queries Notion).
    existing: (
        dict[str, ExistingRow] | Callable[[tuple[str, str] | None], dict[str, ExistingRow]] | None
    ) = None
    rules: RuleSet = field(default_factory=RuleSet.builtin)
    categories: Categories = field(default_factory=Categories.preset)
    cleaning: CleaningRules = field(default_factory=CleaningRules.builtin)
    # Without a model, unclassified rows are marked needs_review right away (CLI mode).
    mark_unclassified: bool = False


def parse_bill(path: str | Path, options: ParseOptions | None = None) -> ParseResult:
    options = options or ParseOptions()
    path = Path(path)
    tables = load_bill(path, options.password)
    if len(tables) > 1:
        raise B2NError(
            "multiple_bills",
            f"压缩包里有 {len(tables)} 份账单：{', '.join(t.name for t in tables)}",
            "请解压后对每份账单分别运行 b2n parse",
        )
    table = tables[0]
    adapter_output = get_adapter(table.platform).parse(table.rows)
    result = ParseResult(
        source=SourceInfo(file=path.name, platform=table.platform, period=adapter_output.period),
        warnings=list(adapter_output.warnings),
        categories=list(options.categories),
    )
    parsed = adapter_output.transactions

    # Stage 4: clean
    cleaned = clean(parsed, options.cleaning)
    result.skipped = cleaned.skipped

    # Stage 5: rule-based classification
    classify(cleaned.kept, options.rules, options.categories, options.cleaning.model_excluded_flags)

    # Stage 6: dedup
    existing = options.existing
    if callable(existing):
        existing = existing(result.source.period)
    if existing is None:
        to_write = cleaned.kept
        dedup_stats = {"duplicate": 0, "status_changed": 0, "in_file_duplicate": 0}
        if parsed:
            result.warnings.append("未提供已有记录（--existing 或直连查询），本次未去重")
    else:
        deduped = dedup(cleaned.kept, existing)
        by_key = {t.key: t for t in cleaned.kept}
        to_write = deduped.new + [by_key[k] for k in deduped.updates]
        result.duplicates = [k for k in deduped.duplicates if k not in deduped.updates]
        result.updates = dict(deduped.updates)
        dedup_stats = {
            "duplicate": len(result.duplicates),
            "status_changed": len(deduped.status_changed),
            "in_file_duplicate": len(deduped.in_file_duplicates),
        }
        for key in deduped.in_file_duplicates:
            result.warnings.append(f"交易单号重复出现在同一账单中，只保留第一条：{key}")
        unresolved = [k for k in deduped.status_changed if k not in deduped.updates]
        if unresolved:
            result.warnings.append(
                f"{len(unresolved)} 条已导入记录的状态有变化（例如待收货→交易成功），MCP 模式下不自动更新"
            )

    result.transactions = to_write
    result.unknown_merchants = unknown_merchants(
        [t for t in to_write if t.key not in result.updates], options.cleaning.model_excluded_flags
    )
    if options.mark_unclassified:
        mark_needs_review(result)
    result.stats = compute_stats(result, len(parsed), dedup_stats)
    return result


def mark_needs_review(result: ParseResult) -> None:
    """Rows still without category (and not deliberately left open) get needs_review."""
    unknown = {m.counterparty for m in result.unknown_merchants}
    for tx in result.transactions:
        if tx.category is None and (tx.counterparty or tx.title) in unknown:
            tx.add_flag(Flag.NEEDS_REVIEW)


def compute_stats(
    result: ParseResult, total: int, dedup_stats: dict[str, int] | None = None
) -> dict[str, int]:
    rows: list[Transaction] = result.transactions
    stats = {
        "total": total,
        "new": len([t for t in rows if t.key not in result.updates]),
        "update": len(result.updates),
        "skipped": len(result.skipped),
        "flagged": len([t for t in rows if t.flags]),
        "classified_by_rule": len(
            [
                t
                for t in rows
                if t.classified_by in ("user", "agent", "builtin", "platform", "cleaning")
            ]
        ),
        "classified_by_model": len([t for t in rows if t.classified_by == "model"]),
        "unclassified": len([t for t in rows if t.category is None]),
        "needs_review": len([t for t in rows if t.has_flag(Flag.NEEDS_REVIEW)]),
        "unknown_merchants": len(result.unknown_merchants),
    }
    if dedup_stats is None:
        dedup_stats = {
            k: result.stats.get(k, 0) for k in ("duplicate", "status_changed", "in_file_duplicate")
        }
    stats.update(dedup_stats)
    return stats
