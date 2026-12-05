"""Optional input source: pull the bill zip from a mailbox over IMAP.

Kept for users of the original workflow: 微信/支付宝 mail the bill (WeChat as
a download link, Alipay as an attachment) and the user mails themselves the
zip password with the subject ``wechatpay解压密码123456`` /
``alipay解压密码123456``. Produces the same zip the rest of the pipeline
reads. Only the standard library is used.
"""

from __future__ import annotations

import contextlib
import email
import imaplib
import logging
import re
import urllib.request
from dataclasses import dataclass
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from bill2notion.adapters import get_adapter
from bill2notion.errors import B2NError

log = logging.getLogger("bill2notion.email")
SCAN_LIMIT = 300  # newest messages to look at
EXPIRED_MARKER = "请在微信中重新申请导出"
_UNSAFE = re.compile(r'[\\/*?:"<>|\r\n]')


@dataclass
class FetchedBill:
    platform: str
    path: Path
    password: str | None

    def to_dict(self) -> dict:
        # The password itself is never printed.
        return {
            "platform": self.platform,
            "file": str(self.path),
            "password_found": bool(self.password),
        }


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("http://", "https://")):
                self.links.append(href)


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for part, encoding in decode_header(value):
        parts.append(
            part.decode(encoding or "utf-8", errors="replace") if isinstance(part, bytes) else part
        )
    return "".join(parts)


def safe_name(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return _UNSAFE.sub("", base).strip(". ") or "bill.zip"


class MailboxFetcher:
    def __init__(self, username: str, password: str, imap_host: str, dest: Path):
        self.username = username
        self.password = password
        self.imap_host = imap_host
        self.dest = dest
        self.mail: imaplib.IMAP4_SSL | None = None
        self._uids: list[bytes] = []

    def __enter__(self) -> MailboxFetcher:
        try:
            self.mail = imaplib.IMAP4_SSL(self.imap_host)
            if self.imap_host.endswith("163.com") or self.imap_host.endswith("126.com"):
                imaplib.Commands["ID"] = ("AUTH", "NONAUTH")
                self.mail._simple_command("ID", '("name" "bill2notion" "version" "0.2")')
            self.mail.login(self.username, self.password)
            self.mail.select("INBOX")
            _, data = self.mail.uid("search", None, "ALL")
            self._uids = list(reversed(data[0].split()))[:SCAN_LIMIT]
        except (imaplib.IMAP4.error, OSError) as exc:
            raise B2NError(
                "email_login_failed",
                f"无法登录邮箱：{type(exc).__name__}",
                "检查 EMAIL_USERNAME / EMAIL_PASSWORD（授权码）/ EMAIL_IMAP_URL，并确认已开启 IMAP",
            ) from exc
        return self

    def __exit__(self, *exc) -> None:
        if self.mail is not None:
            with contextlib.suppress(Exception):
                self.mail.logout()

    def _message(self, uid: bytes) -> tuple[str, str, Message]:
        assert self.mail is not None
        _, data = self.mail.uid("fetch", uid, "(BODY.PEEK[])")
        message = email.message_from_bytes(data[0][1])
        _, sender = parseaddr(_decode(message.get("From")))
        return sender.lower(), _decode(message.get("Subject")), message

    def find_password(self, platform: str) -> str | None:
        pattern = re.compile(rf"^{platform}解压密码(\d{{6}})$")
        for uid in self._uids:
            sender, subject, _ = self._message(uid)
            if sender == self.username.lower():
                match = pattern.match(subject.strip())
                if match:
                    return match.group(1)
        return None

    def fetch_bill(self, platform: str) -> Path | None:
        sender_address = get_adapter(platform).email_sender
        for uid in self._uids:
            sender, subject, message = self._message(uid)
            if sender == sender_address:
                log.info("found %s bill mail", platform)
                path = self._save_from(message)
                if path:
                    return path
        return None

    def _save_from(self, message: Message) -> Path | None:
        self.dest.mkdir(parents=True, exist_ok=True)
        for part in message.walk():
            filename = _decode(part.get_filename())
            if filename and filename.lower().endswith(".zip"):
                path = self.dest / safe_name(filename)
                path.write_bytes(part.get_payload(decode=True) or b"")
                return path
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                parser = _LinkParser()
                parser.feed(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
                for url in parser.links:
                    path = self._download(url)
                    if path:
                        return path
        return None

    def _download(self, url: str) -> Path | None:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                content = response.read()
                disposition = response.headers.get("Content-Disposition") or ""
        except Exception as exc:
            log.info("skip link (%s)", type(exc).__name__)
            return None
        match = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disposition)
        if not match:
            if EXPIRED_MARKER in content.decode("utf-8", errors="ignore"):
                raise B2NError(
                    "bill_link_expired",
                    "微信账单下载链接已过期或下载次数超限",
                    "请在微信中重新申请导出账单，并重新发送解压密码邮件",
                )
            return None
        path = self.dest / safe_name(unquote(match.group(1)))
        path.write_bytes(content)
        return path


def fetch_bills(
    platforms: list[str],
    *,
    username: str,
    password: str,
    imap_host: str,
    dest: Path,
) -> list[FetchedBill]:
    results = []
    with MailboxFetcher(username, password, imap_host, dest) as mailbox:
        for platform in platforms:
            zip_password = mailbox.find_password(platform)
            path = mailbox.fetch_bill(platform)
            if path is None:
                raise B2NError(
                    "bill_email_not_found",
                    f"邮箱中没有找到 {platform} 账单邮件",
                    "确认已在微信/支付宝中申请导出账单并发送到该邮箱",
                )
            if zip_password is None:
                log.warning("no password mail for %s", platform)
            results.append(FetchedBill(platform, path, zip_password))
    return results
