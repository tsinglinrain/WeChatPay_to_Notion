"""Compatibility shell for the original ``python main.py`` workflow.

Same interaction as before (choose 0 / 1 / 2), now backed by the bill2notion
pipeline: ``b2n fetch-email --import`` downloads the bill zip from your mailbox
and imports it with dedup, cleaning and retries. Any arguments are passed
straight to ``b2n``, e.g. ``python main.py parse bill.zip --password 123456``.

Prefer the installed command: ``uv run b2n ...`` (see README).
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    from bill2notion.cli import main as b2n
except ImportError:  # running from a plain checkout without `pip install -e .`
    # Appended (not prepended) so installed packages such as the real
    # notion_client SDK always win over same-named legacy folders in src/.
    sys.path.append(str(Path(__file__).resolve().parent / "src"))
    from bill2notion.cli import main as b2n

PLATFORMS = {"0": ["wechatpay"], "1": ["alipay"], "2": ["wechatpay", "alipay"]}


def main() -> int:
    if len(sys.argv) > 1:
        return b2n(sys.argv[1:])
    choice = input("Select platform (0: wechatpay, 1: alipay, 2: all): ").strip()
    if choice not in PLATFORMS:
        print("Invalid input. Please enter 0, 1, or 2.")
        return 2
    argv = ["fetch-email", "--import", "--human"]
    for platform in PLATFORMS[choice]:
        argv += ["--platform", platform]
    return b2n(argv)


if __name__ == "__main__":
    raise SystemExit(main())
