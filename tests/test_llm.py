import io
import json

import pytest

from bill2notion import llm
from bill2notion.categories import Categories
from bill2notion.errors import B2NError
from bill2notion.models import UnknownMerchant

CATS = Categories.preset()
MERCHANTS = [
    UnknownMerchant("杭州某某餐饮管理有限公司", ["点餐…"], 2, "50.00", "expense", ["商户消费"]),
    UnknownMerchant("某某科技有限公司", ["会员"], 1, "15.00", "expense", ["商户消费"]),
]


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("B2N_LLM_BASE_URL", "http://llm.local/v1/")
    monkeypatch.setenv("B2N_LLM_MODEL", "m")
    monkeypatch.setenv("B2N_LLM_API_KEY", "sk-secret")


def fake_urlopen(content, sent):
    def urlopen(request, timeout):
        sent.append(request)
        body = {"choices": [{"message": {"content": content}}]}
        return Reply(json.dumps(body, ensure_ascii=False).encode())

    return urlopen


def test_classify_sends_minimal_data_and_sanitizes(env, monkeypatch):
    sent = []
    answer = json.dumps(
        {
            "classifications": [
                {
                    "counterparty": "杭州某某餐饮管理有限公司",
                    "merchant": "某面馆",
                    "category": "餐饮",
                    "confidence": 0.9,
                    "save_rule": True,
                },
                {"counterparty": "某某科技有限公司", "category": "宵夜", "confidence": 0.9},
                {"counterparty": "不在列表里的", "category": "餐饮"},
            ]
        },
        ensure_ascii=False,
    )
    monkeypatch.setattr(
        llm.urllib.request, "urlopen", fake_urlopen("```json\n" + answer + "\n```", sent)
    )
    config = llm.LLMConfig.from_env()
    result = llm.classify_merchants(MERCHANTS, CATS, config)
    assert result[0]["category"] == "餐饮" and result[0]["save_rule"] is True
    assert (
        result[1]["category"] is None and result[1]["confidence"] == 0.0
    )  # invented category dropped
    assert len(result) == 2
    (request,) = sent
    assert request.full_url == "http://llm.local/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer sk-secret"
    payload = request.data.decode()
    assert "50.00" not in payload and "total_amount" not in payload  # no amounts


def test_http_error_does_not_leak_key(env, monkeypatch):
    def urlopen(request, timeout):
        raise llm.urllib.error.HTTPError(request.full_url, 401, "unauthorized", {}, None)

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    with pytest.raises(B2NError) as err:
        llm.classify_merchants(MERCHANTS, CATS, llm.LLMConfig.from_env())
    assert err.value.code == "llm_failed" and "sk-secret" not in json.dumps(err.value.to_dict())


def test_not_configured(monkeypatch):
    monkeypatch.delenv("B2N_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("B2N_LLM_MODEL", raising=False)
    assert llm.LLMConfig.from_env() is None


def test_import_uses_model_when_configured(env, monkeypatch, capsys, fake, client, tmp_path):
    from bill2notion import cli
    from bill2notion.notion import connect as connect_mod
    from bill2notion.notion.connect import ModeDecision

    from builders import write_wechat_xlsx

    monkeypatch.setenv("B2N_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("NOTION_TOKEN", "secret_test")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(connect_mod, "connect", lambda: client)
    monkeypatch.setattr(
        connect_mod,
        "detect_mode",
        lambda requested=None, **kw: ModeDecision(requested or "direct", "t", True, True),
    )
    answer = json.dumps(
        {
            "classifications": [
                {"counterparty": "杭州某某贸易有限公司", "category": "购物", "confidence": 0.95}
            ]
        },
        ensure_ascii=False,
    )
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen(answer, []))

    cli.main(["init", "--parent", fake.add_parent_page()])
    capsys.readouterr()
    bill = str(write_wechat_xlsx(tmp_path / "w.xlsx"))
    assert cli.main(["import", bill]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["classify"]["rows_classified"] == 1
    assert out["stats"]["classified_by_model"] == 1 and out["push"]["created"] == 12
