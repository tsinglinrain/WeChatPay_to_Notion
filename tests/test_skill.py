"""The skill bundle works on its own: launcher + bundled library, no repo on sys.path."""

import importlib.util
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_builder():
    spec = importlib.util.spec_from_file_location("build_skill", ROOT / "skills" / "build_skill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_skill_md_frontmatter():
    text = (ROOT / "skills" / "bill2notion" / "SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S).group(1)
    assert "name: bill2notion" in front
    description = re.search(r"description: (.*)", front).group(1)
    assert 0 < len(description) <= 1024
    for ref in re.findall(r"\]\((references/[^)]+)\)", text):
        assert (ROOT / "skills" / "bill2notion" / ref).is_file()


def test_bundle_runs_isolated(tmp_path):
    zip_path = load_builder().build(tmp_path / "dist")
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "bill2notion/SKILL.md" in names
        assert "bill2notion/lib/bill2notion/rules/cleaning.yaml" in names
        assert not any("__pycache__" in n for n in names)
        zf.extractall(tmp_path / "skill")
    launcher = tmp_path / "skill" / "bill2notion" / "scripts" / "b2n.py"
    done = subprocess.run(
        [sys.executable, "-I", str(launcher), "schema", "--json-schema"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["title"] == "Bill2Notion ParseResult"
