"""Open the password-protected zip files WeChat Pay and Alipay send out.

WeChat uses AES encryption, Alipay classic ZipCrypto; pyzipper handles both.
Members are read into memory, never extracted to disk.
"""

from __future__ import annotations

import contextlib
from pathlib import Path, PurePath

from bill2notion.errors import B2NError

BILL_SUFFIXES = (".xlsx", ".csv")
_UTF8_FLAG = 0x800


def _member_name(info) -> str:
    """Recover Chinese file names stored as GBK without the UTF-8 flag."""
    name = info.filename
    if not info.flag_bits & _UTF8_FLAG:
        with contextlib.suppress(UnicodeEncodeError, UnicodeDecodeError):
            name = name.encode("cp437").decode("gbk")
    return PurePath(name.replace("\\", "/")).name


def read_zip_members(path: Path, password: str | None) -> list[tuple[str, bytes]]:
    """Return ``(file name, bytes)`` for every bill table inside the zip."""
    try:
        import pyzipper
    except ImportError as exc:  # pragma: no cover - dependency is mandatory
        raise B2NError("missing_dependency", "未安装 pyzipper", "pip install pyzipper") from exc

    pwd = password.encode() if password else None
    members: list[tuple[str, bytes]] = []
    try:
        with pyzipper.AESZipFile(path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = _member_name(info)
                if not name.lower().endswith(BILL_SUFFIXES):
                    continue
                encrypted = bool(info.flag_bits & 0x1)
                if encrypted and not pwd:
                    raise B2NError(
                        "password_required",
                        "压缩包已加密，需要解压密码",
                        "解压密码是微信支付/支付宝发给你的 6 位数字，通过 --password 传入",
                        exit_code=2,
                    )
                try:
                    members.append((name, archive.read(info, pwd=pwd)))
                except RuntimeError as exc:
                    if "password" in str(exc).lower():
                        raise B2NError(
                            "bad_password",
                            "解压密码不正确",
                            "请核对微信支付/支付宝发送的 6 位解压密码",
                            exit_code=2,
                        ) from exc
                    raise
    except B2NError:
        raise
    except Exception as exc:  # BadZipFile and friends
        raise B2NError("unreadable_file", f"无法打开压缩包：{type(exc).__name__}") from exc

    if not members:
        raise B2NError("no_bill_in_zip", "压缩包里没有找到 xlsx 或 csv 账单文件")
    return members
