"""Rule data shipped with the package (YAML), plus a loader."""

from __future__ import annotations

from functools import cache
from importlib import resources
from typing import Any

import yaml


@cache
def _load(name: str) -> Any:
    text = resources.files(__name__).joinpath(name).read_text(encoding="utf-8")
    return yaml.safe_load(text)


def load_builtin(name: str) -> Any:
    """Load ``rules/<name>`` (cached; callers must not mutate the result)."""
    return _load(name)
