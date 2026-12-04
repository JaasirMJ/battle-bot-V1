"""Cost limits. With no per-call cost the limit becomes time and tokens.
Cap revision loops at 2, set a time budget per run, show time and tokens after each run,
and stop and ask when the budget is hit."""
from __future__ import annotations

import time

from .config import settings


class BudgetExceeded(Exception):
    def __init__(self, what: str, used, limit):
        super().__init__(f"{what} budget hit: {used} of {limit}")
        self.what, self.used, self.limit = what, used, limit


class RunBudget:
    def __init__(self, max_seconds: float | None = None, max_tokens: int | None = None,
                 max_revisions: int | None = None):
        self.max_seconds = float(max_seconds if max_seconds is not None else settings.RUN_TIME_BUDGET_S)
        self.max_tokens = int(max_tokens if max_tokens is not None else settings.RUN_TOKEN_BUDGET)
        self.max_revisions = min(int(max_revisions if max_revisions is not None else settings.MAX_REVISION_LOOPS), 2)
        self.started = time.monotonic()
        self.tokens = 0
        self.calls = 0

    @property
    def seconds(self) -> float:
        return round(time.monotonic() - self.started, 2)

    def add(self, tokens: int) -> None:
        self.tokens += int(tokens or 0)
        self.calls += 1

    def check(self) -> None:
        """Called before every model call."""
        if self.seconds >= self.max_seconds:
            raise BudgetExceeded("time (s)", self.seconds, self.max_seconds)
        if self.tokens >= self.max_tokens:
            raise BudgetExceeded("tokens", self.tokens, self.max_tokens)

    def report(self) -> dict:
        return {"seconds": self.seconds, "tokens": self.tokens, "model_calls": self.calls,
                "limit_seconds": self.max_seconds, "limit_tokens": self.max_tokens,
                "max_revisions": self.max_revisions}
