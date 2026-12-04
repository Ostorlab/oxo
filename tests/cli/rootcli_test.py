"""Unit tests for the oxo root CLI."""

import logging
from collections.abc import Iterator

import pytest
from click import testing as click_testing
from pytest_mock import plugin

from ostorlab import auto_updater
from ostorlab.cli import rootcli

OXO_LOGGER = "ostorlab.runtimes.local.runtime"
THIRD_PARTY_LOGGERS = ("sqlalchemy.engine.Engine", "httpx")


@pytest.fixture
def restored_logger_levels() -> Iterator[None]:
    """Restore the level of every registered logger, since the verbosity flags mutate process global state."""
    levels = {
        name: logging.getLogger(name).level
        for name in list(logging.root.manager.loggerDict)
    }
    yield
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


def testRootCli_whenVerboseIsEnabled_raisesOxoLoggersVerbosity(
    restored_logger_levels: None,
) -> None:
    """`-v` must surface oxo's own logs."""
    logging.getLogger(OXO_LOGGER).setLevel(logging.NOTSET)
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["-v", "scan", "--help"])

    assert result.exit_code == 0, result.output
    assert logging.getLogger(OXO_LOGGER).level == logging.INFO


def testRootCli_whenVerboseIsEnabled_keepsThirdPartyLoggersQuiet(
    restored_logger_levels: None,
) -> None:
    """SQLAlchemy echoes every statement and PRAGMA at INFO, which drowns the oxo logs `-v` is asked for."""
    for name in THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["-v", "scan", "--help"])

    assert result.exit_code == 0, result.output
    for name in THIRD_PARTY_LOGGERS:
        assert logging.getLogger(name).level == logging.NOTSET


def testRootCli_whenDebugIsEnabled_raisesOxoLoggersVerbosityOnly(
    restored_logger_levels: None,
) -> None:
    """`-d` goes through the same filtering as `-v`, and must not turn the library internals on either."""
    logging.getLogger(OXO_LOGGER).setLevel(logging.NOTSET)
    for name in THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    runner = click_testing.CliRunner()

    result = runner.invoke(rootcli.rootcli, ["-d", "scan", "--help"])

    assert result.exit_code == 0, result.output
    assert logging.getLogger(OXO_LOGGER).level == logging.DEBUG
    for name in THIRD_PARTY_LOGGERS:
        assert logging.getLogger(name).level == logging.NOTSET


def testRootCli_whenAutoUpdateIsNotSet_doesNotUpdate(
    mocker: plugin.MockerFixture,
) -> None:
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update"
    )

    result = click_testing.CliRunner().invoke(rootcli.rootcli, ["scan", "--help"])

    assert result.exit_code == 0, result.output
    get_update_mock.assert_not_called()


def testRootCli_whenAutoUpdateFindsANewVersion_installsItAndRestartsTheCommand(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    install_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "install_version", return_value=True
    )
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    install_mock.assert_called_once_with(target_version="2.26.0")
    restart_mock.assert_called_once()


def testRootCli_whenAutoUpdateFindsNoNewVersion_runsTheCommandWithoutRestarting(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value=None
    )
    install_mock = mocker.patch.object(auto_updater.AutoUpdater, "install_version")
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    install_mock.assert_not_called()
    restart_mock.assert_not_called()


def testRootCli_whenAutoUpdateInstallFails_runsTheCommandWithoutRestarting(
    mocker: plugin.MockerFixture, outside_official_docker_image: None
) -> None:
    mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update", return_value="2.26.0"
    )
    mocker.patch.object(auto_updater.AutoUpdater, "install_version", return_value=False)
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "Could not update oxo to 2.26.0" in result.output
    restart_mock.assert_not_called()


def testRootCli_whenAutoUpdateRunsInTheOfficialDockerImage_skipsTheUpdateAndRunsTheCommand(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        auto_updater.AutoUpdater,
        "is_running_in_official_docker_image",
        return_value=True,
    )
    get_update_mock = mocker.patch.object(
        auto_updater.AutoUpdater, "get_available_update"
    )
    restart_mock = mocker.patch.object(auto_updater.AutoUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "auto update is skipped" in result.output
    get_update_mock.assert_not_called()
    restart_mock.assert_not_called()
