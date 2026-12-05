"""Error type shared by every stage.

Every failure that reaches the CLI is a :class:`B2NError`, so the CLI can print
``{"error": {"code", "message", "hint"}}`` and exit non-zero. Messages must never
contain tokens, zip passwords or full account numbers.
"""

from __future__ import annotations


class B2NError(Exception):
    """A user-facing error with a stable machine-readable code."""

    def __init__(self, code: str, message: str, hint: str | None = None, *, exit_code: int = 1):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.exit_code = exit_code

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "hint": self.hint}}
