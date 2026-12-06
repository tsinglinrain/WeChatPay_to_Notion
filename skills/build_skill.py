"""Build dist/bill2notion-skill.zip: the skill folder plus a copy of the library.

The bundled ``lib/bill2notion`` lets scripts/b2n.py work in agent sandboxes
without network access to GitHub. Upload the zip as a custom skill, or
unzip it into ``~/.claude/skills/``.

    uv run python skills/build_skill.py [--out dist]
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "bill2notion"
LIBRARY = ROOT / "src" / "bill2notion"
SKIP_DIRS = {"__pycache__"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def _files(base: Path):
    for path in sorted(base.rglob("*")):
        if path.is_file() and not SKIP_DIRS & set(path.parts) and path.suffix not in SKIP_SUFFIXES:
            yield path


def build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "bill2notion-skill.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in _files(SKILL):
            zf.write(path, Path("bill2notion") / path.relative_to(SKILL))
        for path in _files(LIBRARY):
            zf.write(path, Path("bill2notion") / "lib" / "bill2notion" / path.relative_to(LIBRARY))
        zf.write(ROOT / "LICENSE", Path("bill2notion") / "LICENSE")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(ROOT / "dist"))
    print(build(Path(parser.parse_args().out)))


if __name__ == "__main__":
    main()
