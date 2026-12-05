"""Email input source, fully offline: messages are built in memory, HTTP is mocked."""

import io
from email.message import EmailMessage

import pytest

from bill2notion.errors import B2NError
from bill2notion.ingest import email_source
from bill2notion.ingest.email_source import MailboxFetcher, safe_name

ME = "me@example.com"


def message(sender, subject, *, zip_name=None, html=None):
    msg = EmailMessage()
    msg["From"] = f"Sender <{sender}>"
    msg["To"] = ME
    msg["Subject"] = subject
    msg.set_content("hi")
    if html:
        msg.add_alternative(html, subtype="html")
    if zip_name:
        msg.add_attachment(
            b"PK-zip-bytes", maintype="application", subtype="zip", filename=zip_name
        )
    return msg


@pytest.fixture
def mailbox(tmp_path, monkeypatch):
    box = MailboxFetcher(ME, "pw", "imap.example.com", tmp_path / "att")
    messages = {}

    def add(uid, msg):
        messages[uid] = msg
        box._uids = sorted(messages, reverse=True)

    def fake_message(uid):
        msg = messages[uid]
        from email.utils import parseaddr

        return parseaddr(msg["From"])[1].lower(), str(msg["Subject"]), msg

    monkeypatch.setattr(box, "_message", fake_message)
    box.add = add
    return box


def test_password_from_self_sent_mail(mailbox):
    mailbox.add(b"1", message("other@example.com", "wechatpay解压密码111111"))
    mailbox.add(b"2", message(ME, "wechatpay解压密码123456"))
    mailbox.add(b"3", message(ME, "alipay解压密码654321"))
    assert mailbox.find_password("wechatpay") == "123456"
    assert mailbox.find_password("alipay") == "654321"


def test_alipay_attachment_saved(mailbox):
    mailbox.add(
        b"1",
        message(
            "service@mail.alipay.com", "支付宝交易流水明细", zip_name="支付宝交易明细(20240801).zip"
        ),
    )
    path = mailbox.fetch_bill("alipay")
    assert path.name == "支付宝交易明细(20240801).zip"
    assert path.read_bytes() == b"PK-zip-bytes"


class FakeResponse(io.BytesIO):
    def __init__(self, data, headers):
        super().__init__(data)
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_wechat_download_link(mailbox, monkeypatch):
    html = '<a href="https://tenpay.example/download?x=1">下载</a>'
    mailbox.add(b"1", message("wechatpay@tencent.com", "微信支付-账单流水文件", html=html))
    headers = {
        "Content-Disposition": "attachment; filename=%E5%BE%AE%E4%BF%A1%E6%94%AF%E4%BB%98%E8%B4%A6%E5%8D%95.zip"
    }
    monkeypatch.setattr(
        email_source.urllib.request, "urlopen", lambda url, timeout: FakeResponse(b"PK..", headers)
    )
    path = mailbox.fetch_bill("wechatpay")
    assert path.name == "微信支付账单.zip"


def test_wechat_expired_link(mailbox, monkeypatch):
    html = '<a href="https://tenpay.example/download">下载</a>'
    mailbox.add(b"1", message("wechatpay@tencent.com", "微信支付-账单流水文件", html=html))
    body = "当前文件已过期，请在微信中重新申请导出".encode()
    monkeypatch.setattr(
        email_source.urllib.request, "urlopen", lambda url, timeout: FakeResponse(body, {})
    )
    with pytest.raises(B2NError) as err:
        mailbox.fetch_bill("wechatpay")
    assert err.value.code == "bill_link_expired"


def test_safe_name_strips_paths():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("a:b*c?.zip") == "abc.zip"


def test_fetch_email_requires_config(monkeypatch, capsys, tmp_path):
    from bill2notion import cli

    monkeypatch.chdir(tmp_path)
    for key in ("EMAIL_USERNAME", "EMAIL_PASSWORD", "EMAIL_IMAP_URL"):
        monkeypatch.delenv(key, raising=False)
    assert cli.main(["fetch-email"]) == 2
    assert "missing_email_config" in capsys.readouterr().out
