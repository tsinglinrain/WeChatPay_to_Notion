"""The time written to Notion must equal the time printed on the bill.

Notion's API: when ``time_zone`` is given, ``start`` must have no offset;
otherwise ``start`` carries the offset. The old code sent ``...Z`` *and*
``time_zone: Asia/Shanghai``, which could shift rows by 8 hours.
"""

from datetime import datetime, timedelta, timezone

from bill2notion.adapters import get_adapter
from bill2notion.ingest import load_bill
from bill2notion.notion.properties import build_page_properties

from builders import write_wechat_xlsx

CST = timezone(timedelta(hours=8))


def _rows(tmp_path):
    (table,) = load_bill(write_wechat_xlsx(tmp_path / "b.xlsx"))
    return get_adapter(table.platform).parse(table.rows).transactions


def test_date_property_has_offset_and_no_time_zone(tmp_path):
    tx = _rows(tmp_path)[0]
    date = build_page_properties(tx)["Date"]["date"]
    assert "time_zone" not in date
    assert date["start"] == "2026-11-05T08:08:50+08:00"


def test_notion_wall_time_equals_bill_time(tmp_path):
    """Interpreting the sent value in Asia/Shanghai gives back the bill's wall time."""
    for tx in _rows(tmp_path):
        start = build_page_properties(tx)["Date"]["date"]["start"]
        shown = datetime.fromisoformat(start).astimezone(CST).strftime("%Y-%m-%d %H:%M:%S")
        assert shown == tx.raw["交易时间"]


def test_utc_instant_is_eight_hours_earlier(tmp_path):
    tx = _rows(tmp_path)[0]
    start = build_page_properties(tx)["Date"]["date"]["start"]
    utc = datetime.fromisoformat(start).astimezone(timezone.utc)
    assert utc.strftime("%Y-%m-%d %H:%M:%S") == "2026-11-05 00:08:50"
