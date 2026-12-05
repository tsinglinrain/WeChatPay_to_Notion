import pytest

from bill2notion.categories import Categories
from bill2notion.config import Config, load_config
from bill2notion.errors import B2NError
from bill2notion.notion.client import notion_id, page_values
from bill2notion.notion.init import adopt_database, find_managed, init_databases
from bill2notion.notion.schema import BILLS_MARKER, FieldMap


def test_notion_id_from_links():
    raw = "1a2b3c4d5e6f78901a2b3c4d5e6f7890"
    expected = "1a2b3c4d-5e6f-7890-1a2b-3c4d5e6f7890"
    assert notion_id(raw) == expected
    assert (
        notion_id(f"https://www.notion.so/ws/My-Page-{raw}?v=00000000000000000000000000000000")
        == expected
    )
    with pytest.raises(B2NError):
        notion_id("not a link")


def test_init_creates_both_databases_once(fake, client):
    parent = fake.add_parent_page()
    first = init_databases(client, parent)
    assert first["bills"].created and first["rules"].created
    props = fake.data_sources[first["bills"].data_source_id]["properties"]
    assert {"Name", "Price", "Import Key", "Import Batch", "Flags"} <= set(props)
    assert props["Price"]["number"]["format"] == "yuan"
    rules_props = fake.data_sources[first["rules"].data_source_id]["properties"]
    assert rules_props["Enabled"]["type"] == "checkbox"

    second = init_databases(client, parent)
    assert not second["bills"].created and not second["rules"].created
    assert second["bills"].data_source_id == first["bills"].data_source_id
    assert len(fake.databases) == 2


def test_init_unshared_parent_gives_hint(fake, client):
    with pytest.raises(B2NError) as err:
        init_databases(client, "1a2b3c4d5e6f78901a2b3c4d5e6f7890")
    assert err.value.code == "notion_access_denied"
    assert "Connections" in err.value.hint


def test_init_restores_missing_fields(fake, client):
    parent = fake.add_parent_page()
    refs = init_databases(client, parent)
    client.update_data_source(refs["bills"].data_source_id, properties={"Import Batch": None})
    again = init_databases(client, parent)
    assert again["bills"].added_fields == ["Import Batch"]


def legacy_database(fake, client):
    """The original template: 11 fields, Category options are platform categories."""
    parent = fake.add_parent_page()
    db = client.create_database(
        parent_page_id=parent,
        title="账单",
        description="我的账单",
        properties={
            "Name": {"title": {}},
            "Price": {"number": {"format": "yuan"}},
            "Transaction Type": {"select": {"options": [{"name": "支出"}, {"name": "收入"}]}},
            "Category": {"select": {"options": [{"name": "商户消费", "color": "blue"}]}},
            "Date": {"date": {}},
            "From": {"select": {"options": [{"name": "WeChatPay"}]}},
            "Counterparty": {"rich_text": {}},
            "Remarks": {"rich_text": {}},
            "Transaction Number": {"rich_text": {}},
            "Merchant Tracking Number": {"rich_text": {}},
            "Payment Method": {"select": {}},
        },
    )
    ds_id = db["data_sources"][0]["id"]
    for txid in ("111", "222"):
        client.create_page(
            ds_id,
            {
                "Name": {"title": [{"text": {"content": "x"}}]},
                "From": {"select": {"name": "WeChatPay"}},
                "Transaction Number": {"rich_text": [{"text": {"content": txid}}]},
                "Category": {"select": {"name": "商户消费"}},
            },
        )
    return db, ds_id


def test_adopt_legacy_template(fake, client):
    db, ds_id = legacy_database(fake, client)
    result = adopt_database(client, f"https://www.notion.so/{db['id'].replace('-', '')}?v=123")
    ref = result["bills"]
    assert ref.data_source_id == ds_id and not ref.created
    assert set(ref.added_fields) == {
        "Merchant",
        "Flags",
        "Platform Category",
        "Status",
        "Import Key",
        "Linked",
        "Import Batch",
    }
    schema = fake.data_sources[ds_id]["properties"]
    options = [o["name"] for o in schema["Category"]["select"]["options"]]
    assert options[0] == "商户消费" and "餐饮" in options  # nothing removed, presets added
    assert result["legacy_category_options"] == ["商户消费"]
    # description marker added, old text kept
    description = "".join(t["text"]["content"] for t in fake.databases[db["id"]]["description"])
    assert description.startswith("我的账单") and BILLS_MARKER in description
    # rules database created next to it
    assert result["rules"].created
    # history backfilled
    assert result["backfill"] == {"scanned": 2, "updated": 2, "skipped": 0, "failed": 0}
    keys = sorted(page_values(p)["Import Key"] for p in fake.rows(ds_id))
    assert keys == ["wechatpay:111", "wechatpay:222"]
    # adopted database keeps its title but is discoverable through its marker
    found = find_managed(client, "bills")
    assert found is not None and found.data_source_id == ds_id


def test_adopt_with_renamed_field(fake, client):
    db, ds_id = legacy_database(fake, client)
    client.update_data_source(ds_id, properties={"Remarks": None, "备注": {"rich_text": {}}})
    result = adopt_database(
        client, db["id"], field_map=FieldMap({"remarks": "备注"}), backfill=False
    )
    assert "Remarks" not in result["bills"].added_fields


def test_config_round_trip(tmp_path):
    cfg = Config(
        path=tmp_path / "c" / "config.toml",
        notion={"bills_data_source_id": "abc"},
        fields={"category": "分类"},
        categories={"ignore": ["商户消费"]},
    )
    cfg.save()
    loaded = load_config(cfg.path)
    assert (
        loaded.notion == cfg.notion
        and loaded.fields == cfg.fields
        and loaded.categories == cfg.categories
    )


def test_categories_restricted_to_database_options():
    cats = Categories.preset().restricted_to(["餐饮", "自定义"])
    assert cats.names == ["餐饮", "自定义"]
    assert (
        cats.fits("自定义", "income")
        and cats.fits("餐饮", "expense")
        and not cats.fits("餐饮", "income")
    )
