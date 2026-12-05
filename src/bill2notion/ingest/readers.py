"""Read bill tables (xlsx / csv) into rows of strings, without pandas.

Everything works on in-memory bytes so a decrypted bill never has to be
written to disk.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import PurePath

from bill2notion.errors import B2NError

TEXT_ENCODINGS = ("utf-8-sig", "gb18030")


def cell_to_text(value: object) -> str:
    """Render one spreadsheet cell the way it appears in the CSV export."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        # str(25.9) == "25.9"; Decimal keeps it exact for later parsing.
        return str(Decimal(repr(value)))
    return str(value)


def decode_text(data: bytes) -> str:
    """Decode a CSV export: WeChat uses UTF-8 (with BOM), Alipay uses GBK."""
    for encoding in TEXT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise B2NError(
        "unreadable_file",
        "账单文件既不是 UTF-8 也不是 GBK 编码，无法读取",
        "请确认上传的是微信/支付宝官方导出的原始账单文件",
    )


def read_csv_bytes(data: bytes) -> list[list[str]]:
    text = decode_text(data)
    return [list(row) for row in csv.reader(io.StringIO(text, newline=""))]


def read_xlsx_bytes(data: bytes) -> list[list[str]]:
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - dependency is mandatory
        raise B2NError("missing_dependency", "未安装 openpyxl", "pip install openpyxl") from exc
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise B2NError("unreadable_file", f"无法打开 xlsx 文件：{type(exc).__name__}") from exc
    try:
        sheet = workbook.worksheets[0]
        return [[cell_to_text(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    finally:
        workbook.close()


def read_table_bytes(name: str, data: bytes) -> list[list[str]]:
    suffix = PurePath(name).suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        return read_xlsx_bytes(data)
    if suffix in (".csv", ".txt"):
        return read_csv_bytes(data)
    # Unknown suffix: sniff the zip magic used by xlsx.
    if data[:2] == b"PK":
        return read_xlsx_bytes(data)
    return read_csv_bytes(data)
