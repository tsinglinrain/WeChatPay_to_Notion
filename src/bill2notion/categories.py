"""The user's category system: which categories exist and which direction each belongs to."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from bill2notion.models import Direction
from bill2notion.rules import load_builtin

KINDS = (Direction.EXPENSE.value, Direction.INCOME.value, Direction.NEUTRAL.value)


@dataclass
class Categories:
    """Ordered category names, with an optional kind (expense/income/neutral) each.

    Categories that only exist in the Notion database (added by the user) have no
    kind; they are accepted for any direction.
    """

    names: list[str] = field(default_factory=list)
    kinds: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, data: dict) -> Categories:
        names: list[str] = []
        kinds: dict[str, str] = {}
        for kind in KINDS:
            for name in data.get(kind) or []:
                name = str(name).strip()
                if name and name not in kinds:
                    names.append(name)
                    kinds[name] = kind
        return cls(names, kinds)

    @classmethod
    def from_by_kind(cls, data: dict) -> Categories:
        """Inverse of :meth:`by_kind` (``other`` holds categories without a kind)."""
        result = cls.from_mapping(data)
        for name in data.get("other") or []:
            if name not in result.names:
                result.names.append(name)
        return result

    @classmethod
    def preset(cls) -> Categories:
        return cls.from_mapping(load_builtin("categories.yaml"))

    @classmethod
    def from_file(cls, path: str | Path) -> Categories:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if isinstance(data, list):
            return cls.preset().restricted_to([str(x) for x in data])
        return cls.from_mapping(data)

    def restricted_to(self, available: list[str]) -> Categories:
        """Keep exactly ``available`` (e.g. the options in Notion), reusing known kinds."""
        names = [n for n in dict.fromkeys(a.strip() for a in available) if n]
        return Categories(names, {n: self.kinds[n] for n in names if n in self.kinds})

    def __contains__(self, name: object) -> bool:
        return name in self.names

    def __iter__(self):
        return iter(self.names)

    def __len__(self) -> int:
        return len(self.names)

    def kind(self, name: str) -> str | None:
        return self.kinds.get(name)

    def fits(self, name: str, direction: str) -> bool:
        """Can a transaction going ``direction`` carry category ``name``?"""
        if name not in self.names:
            return False
        kind = self.kinds.get(name)
        return kind is None or direction == Direction.NEUTRAL.value or kind == direction

    def by_kind(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {k: [] for k in KINDS}
        result["other"] = []
        for name in self.names:
            result[self.kinds.get(name, "other")].append(name)
        return {k: v for k, v in result.items() if v}
