"""Result of a doctor check."""

import dataclasses
import enum
from collections.abc import Callable
from typing import Any


class Status(enum.Enum):
    """Outcome of a check, from best to worst."""

    OK = "ok"
    WARNING = "warning"
    ERROR = "error"


@dataclasses.dataclass(frozen=True)
class CheckResult:
    """Result of one check category, e.g. Docker or Disk.

    Attributes:
        name: The category name shown to the user.
        status: The worst outcome of the category.
        summary: A short description of what was found.
        details: The individual findings of the category.
        fix: What to do to fix the problem, None when there is nothing to fix.
    """

    name: str
    status: Status
    summary: str
    details: list[str] = dataclasses.field(default_factory=list)
    fix: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the result, for JSON output and for reporting it to the platform."""
        return {
            "name": self.name,
            "status": self.status.value,
            "summary": self.summary,
            "details": list(self.details),
            "fix": self.fix,
        }


Check = Callable[[], CheckResult]
