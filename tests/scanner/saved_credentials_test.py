"""Unit tests for the scanner identity saved on the machine."""

import pathlib
import stat
import sys

import pytest
from pytest_mock import plugin

from ostorlab.scanner import saved_credentials


def _use_dir(mocker: plugin.MockerFixture, tmp_path: pathlib.Path) -> None:
    mocker.patch(
        "ostorlab.scanner.saved_credentials.configuration_manager.OSTORLAB_PRIVATE_DIR",
        tmp_path,
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has no Unix file permissions"
)
def testSave_always_writesAFileOnlyItsUserCanRead(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    _use_dir(mocker, tmp_path)
    credentials = saved_credentials.SavedCredentials(
        scanner_id="scanner-1", api_key="key", api_url="https://api.example.com"
    )

    saved_credentials.save(credentials)

    mode = stat.S_IMODE((tmp_path / "scanner.json").stat().st_mode)
    assert mode == 0o600
    assert saved_credentials.load() == credentials


def testLoad_whenNothingWasSaved_returnsNone(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    _use_dir(mocker, tmp_path)

    credentials = saved_credentials.load()

    assert credentials is None


def testLoad_whenTheFileIsBroken_returnsNone(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    _use_dir(mocker, tmp_path)
    (tmp_path / "scanner.json").write_text("{not json")

    credentials = saved_credentials.load()

    assert credentials is None


def testSave_whenTheDirectoryCannotBeWritten_doesNotRaise(
    mocker: plugin.MockerFixture, tmp_path: pathlib.Path
) -> None:
    _use_dir(mocker, tmp_path / "missing")
    mocker.patch(
        "ostorlab.scanner.saved_credentials.os.open", side_effect=PermissionError()
    )

    saved_credentials.save(saved_credentials.SavedCredentials(scanner_id="s"))

    assert saved_credentials.load() is None
