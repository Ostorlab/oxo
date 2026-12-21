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


@dataclasses.dataclass(frozen=True)
class Context:
    """What the checks may need to know about the machine's setup.

    Attributes:
        api_key: The Ostorlab API key, None when not logged in.
        scanner_id: The scanner identifier, None when the machine is not set up as a scanner.
        api_url: The Ostorlab API GraphQL endpoint, None for the default one.
        scanner_url: The Ostorlab scanner GraphQL endpoint, None for the default one.
        targets: URLs the scans will reach, to test from this machine and from a container.
    """

    api_key: str | None = None
    scanner_id: str | None = None
    api_url: str | None = None
    scanner_url: str | None = None
    targets: tuple[str, ...] = ()


# A check returns None when it does not apply to this machine, e.g. a scanner check without a scanner id.
Check = Callable[[Context], CheckResult | None]
