#!/usr/bin/env python3
"""Launcher for the bill2notion CLI inside an Agent Skill.

Finds the library in this order:
1. ``../lib/bill2notion``: bundled into the skill zip by skills/build_skill.py
2. ``<repo>/src/bill2notion``: the skill folder is used from a git checkout
3. an installed ``bill2notion`` package
4. installs it: ``$B2N_INSTALL_SPEC`` if set, else the GitHub repository

Missing runtime dependencies (pyzipper, openpyxl, PyYAML) are pip-installed.
Every failure is reported as the CLI's JSON error object.
"""

from __future__ import annotations

import importlib
import json
import os
import site
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SPEC = "bill2notion[notion] @ git+https://github.com/tsinglinrain/WeChatPay_to_Notion.git"
DEPENDENCIES = {"pyzipper": "pyzipper>=0.3.6", "openpyxl": "openpyxl>=3.1", "yaml": "PyYAML>=6.0"}
if sys.version_info < (3, 11):
    DEPENDENCIES["tomli"] = "tomli>=2.0"


def fail(code: str, message: str, hint: str, exit_code: int = 4) -> None:
    print(
        json.dumps({"error": {"code": code, "message": message, "hint": hint}}, ensure_ascii=False)
    )
    sys.exit(exit_code)


def pip_install(*specs: str) -> bool:
    base = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    for extra in ([], ["--user"], ["--user", "--break-system-packages"]):
        done = subprocess.run(base + extra + list(specs), stdout=sys.stderr, stderr=sys.stderr)
        if done.returncode == 0:
            site.addsitedir(site.getusersitepackages())
            importlib.invalidate_caches()
            return True
    return False


def add_local_library() -> None:
    # Appended, not prepended: the old repo layout has a src/notion_client
    # package that must not shadow the real notion-client SDK.
    for candidate in (HERE.parent / "lib", HERE.parents[2] / "src"):
        if (candidate / "bill2notion" / "__init__.py").is_file():
            sys.path.append(str(candidate))
            return


def ensure_library() -> None:
    add_local_library()
    try:
        import bill2notion  # noqa: F401
    except ImportError:
        spec = os.environ.get("B2N_INSTALL_SPEC") or DEFAULT_SPEC
        if not pip_install(spec):
            fail(
                "install_failed",
                f"无法安装 bill2notion（{spec}）",
                "检查网络后重试；或在本机运行 pip install 后再用；也可以设置 B2N_INSTALL_SPEC 指向本地 wheel",
            )


def ensure_dependencies() -> None:
    missing = []
    for module, spec in DEPENDENCIES.items():
        try:
            importlib.import_module(module)
        except ImportError:
            missing.append(spec)
    if missing and not pip_install(*missing):
        fail(
            "missing_dependency",
            f"缺少依赖：{', '.join(missing)}",
            f"运行 {sys.executable} -m pip install {' '.join(missing)}",
        )


def main() -> int:
    if sys.version_info < (3, 10):  # noqa: UP036 - the launcher may run on any python3
        fail(
            "python_too_old",
            f"需要 Python 3.10+，当前 {sys.version.split()[0]}",
            "换用更新的 Python",
        )
    ensure_library()
    ensure_dependencies()
    from bill2notion.cli import main as b2n

    return b2n(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
