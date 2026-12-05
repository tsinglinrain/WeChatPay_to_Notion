"""Stage 1 — ingest: turn a .zip / .xlsx / .csv bill into rows of text.

The platform is recognised from the file content, never from its name.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bill2notion.errors import B2NError
from bill2notion.ingest.archive import read_zip_members
from bill2notion.ingest.detect import detect_platform
from bill2notion.ingest.readers import read_table_bytes


@dataclass
class BillTable:
    name: str
    platform: str
    rows: list[list[str]]


def load_bill(path: str | Path, password: str | None = None) -> list[BillTable]:
    """Read every bill table in ``path`` (a zip may hold one per platform)."""
    path = Path(path)
    if not path.is_file():
        raise B2NError(
            "file_not_found", f"找不到文件：{path.name}", "检查文件路径是否正确", exit_code=2
        )

    data = path.read_bytes()
    if path.suffix.lower() == ".zip" or (
        data[:2] == b"PK" and path.suffix.lower() not in (".xlsx", ".xlsm")
    ):
        members = read_zip_members(path, password)
    else:
        members = [(path.name, data)]

    tables: list[BillTable] = []
    for name, content in members:
        rows = read_table_bytes(name, content)
        platform = detect_platform(rows)
        if platform is None:
            raise B2NError(
                "unknown_platform",
                f"无法识别账单平台：{name}",
                "目前支持微信支付（xlsx/csv）和支付宝（csv）官方导出的账单",
            )
        tables.append(BillTable(name=name, platform=platform, rows=rows))
    return tables


__all__ = ["BillTable", "load_bill", "detect_platform"]
