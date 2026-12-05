"""The real notion-sdk-py transport, driven by an httpx mock (no network)."""

import json

import httpx
import pytest

from bill2notion.notion.client import NOTION_VERSION, NotionClient, NotionError, SdkTransport

pytest.importorskip("notion_client")


def make(handler):
    return SdkTransport(
        "secret_test", http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_sends_version_and_body():
    seen = {}

    def handler(request: httpx.Request):
        seen["version"] = request.headers["Notion-Version"]
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"object": "page", "id": "p1"})

    transport = make(handler)
    transport.request("POST", "pages", body={"parent": {"data_source_id": "d"}, "properties": {}})
    assert seen["version"] == NOTION_VERSION
    assert seen["auth"] == "Bearer secret_test"
    assert seen["body"]["parent"] == {"data_source_id": "d"}
    assert seen["url"].endswith("/v1/pages")


def test_429_converted_with_retry_after():
    def handler(request):
        return httpx.Response(
            429,
            headers={"Retry-After": "2"},
            json={"object": "error", "status": 429, "code": "rate_limited", "message": "slow"},
        )

    with pytest.raises(NotionError) as err:
        make(handler).request("GET", "users/me")
    assert err.value.status == 429 and err.value.retry_after == 2.0 and err.value.retryable


def test_client_retries_through_sdk():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(
                500,
                json={
                    "object": "error",
                    "status": 500,
                    "code": "internal_server_error",
                    "message": "x",
                },
            )
        return httpx.Response(200, json={"object": "user", "id": "bot"})

    client = NotionClient(make(handler), rate=0, sleep=lambda s: None)
    assert client.me()["id"] == "bot"
    assert len(calls) == 3


def test_validation_error_not_retryable():
    def handler(request):
        return httpx.Response(
            400,
            json={"object": "error", "status": 400, "code": "validation_error", "message": "bad"},
        )

    with pytest.raises(NotionError) as err:
        make(handler).request("POST", "pages", body={})
    assert err.value.code == "validation_error" and not err.value.retryable
