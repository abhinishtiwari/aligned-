"""Errors that are safe to show to the user."""
from __future__ import annotations


class ApiError(Exception):
    """A problem the user can read and act on. `message` is shown in the browser as it is."""

    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class AIError(Exception):
    """Gemini could not give a usable answer. Never shown to users; logged only."""

    def __init__(self, message: str, http_status: int = 0):
        super().__init__(message)
        self.http_status = http_status
