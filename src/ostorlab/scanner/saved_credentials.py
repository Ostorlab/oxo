"""The scanner identity and API key saved on this machine when the scanner starts.

`oxo scanner doctor` reads them, so a client can check the scanner without finding its key and identifier again.
The file is only readable by the user that runs the scanner, like the login token in the same directory.
"""

import dataclasses
import json
import logging
import os
import pathlib

from ostorlab import configuration_manager

logger = logging.getLogger(__name__)

FILE_NAME = "scanner.json"


@dataclasses.dataclass(frozen=True)
class SavedCredentials:
    scanner_id: str
    api_key: str | None = None
    api_url: str | None = None
    scanner_url: str | None = None


def _get_path() -> pathlib.Path:
    return configuration_manager.OSTORLAB_PRIVATE_DIR / FILE_NAME


def save(credentials: SavedCredentials) -> None:
    """Save the credentials, readable by this user only. Never raises: the scanner starts anyway."""
    path = _get_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(dataclasses.asdict(credentials), file)
        os.chmod(path, 0o600)
    except OSError as e:
        logger.warning(
            "Could not save the scanner identity for oxo scanner doctor: %s", e
        )


def load() -> SavedCredentials | None:
    """The credentials saved by the last scanner started by this user, None when there are none."""
    try:
        data = json.loads(_get_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        isinstance(data, dict) is False
        or isinstance(data.get("scanner_id"), str) is False
    ):
        return None
    return SavedCredentials(
        scanner_id=data["scanner_id"],
        api_key=data.get("api_key"),
        api_url=data.get("api_url"),
        scanner_url=data.get("scanner_url"),
    )
