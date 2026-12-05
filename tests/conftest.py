from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
def fake():
    from fake_notion import FakeNotion

    return FakeNotion()


@pytest.fixture
def client(fake):
    from bill2notion.notion.client import NotionClient

    return NotionClient(fake, rate=0, sleep=lambda s: None)


@pytest.fixture
def bills_ds_id(fake, client):
    from bill2notion.notion.schema import (
        BILLS_DESCRIPTION,
        BILLS_TITLE,
        api_properties,
        bill_fields,
    )

    parent = fake.add_parent_page()
    db = client.create_database(
        parent_page_id=parent,
        title=BILLS_TITLE,
        description=BILLS_DESCRIPTION,
        properties=api_properties(bill_fields()),
    )
    return db["data_sources"][0]["id"]
