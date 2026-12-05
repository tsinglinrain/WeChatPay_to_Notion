from bill2notion.categories import Categories
from bill2notion.notion.schema import (
    FieldMap,
    api_properties,
    bill_fields,
    ddl,
    ddl_bundle,
    rule_fields,
)

LEGACY_FIELDS = [
    "Name",
    "Price",
    "Transaction Type",
    "Category",
    "Date",
    "From",
    "Counterparty",
    "Remarks",
    "Transaction Number",
    "Merchant Tracking Number",
    "Payment Method",
]


def test_legacy_field_names_unchanged_and_first():
    names = [f.name for f in bill_fields()]
    assert names[: len(LEGACY_FIELDS)] == LEGACY_FIELDS
    assert {
        "Merchant",
        "Flags",
        "Platform Category",
        "Status",
        "Import Key",
        "Linked",
        "Import Batch",
    } <= set(names)


def test_api_properties():
    props = api_properties(bill_fields())
    assert props["Name"] == {"title": {}}
    assert props["Price"] == {"number": {"format": "yuan"}}
    names = [o["name"] for o in props["Category"]["select"]["options"]]
    assert names[:2] == ["餐饮", "交通"] and "内部流转" in names
    assert {o["name"] for o in props["Transaction Type"]["select"]["options"]} == {
        "支出",
        "收入",
        "不计收支",
    }


def test_field_map_renames():
    props = api_properties(bill_fields(), FieldMap({"category": "分类"}))
    assert "分类" in props and "Category" not in props


def test_ddl_format():
    text = ddl(bill_fields())
    assert text.startswith("CREATE TABLE (")
    assert '"Name" TITLE' in text
    assert "\"Price\" NUMBER FORMAT 'yuan'" in text
    assert "\"Transaction Type\" SELECT('支出':red, '收入':green, '不计收支':gray)" in text
    assert '"Date" DATE' in text
    assert '"Flags" MULTI_SELECT(' in text
    rules = ddl(rule_fields())
    assert '"Enabled" CHECKBOX' in rules and '"Pattern" TITLE' in rules


def test_ddl_options_never_contain_commas():
    cats = Categories.from_mapping({"expense": ["a,b"]})
    text = ddl(bill_fields(cats))
    assert "'a，b'" in text


def test_ddl_bundle_has_markers():
    bundle = ddl_bundle()
    assert [b["role"] for b in bundle] == ["bills", "rules"]
    assert "bill2notion:bills:v1" in bundle[0]["description"]
    assert "bill2notion:rules:v1" in bundle[1]["description"]
