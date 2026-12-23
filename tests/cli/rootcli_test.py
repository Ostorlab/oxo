"""Unit tests for the oxo root CLI."""

import logging
from collections.abc import Iterator

import pytest
from click import testing as click_testing
from docker import errors as docker_errors
from pytest_mock import plugin

from ostorlab.auto_update import docker_updater
from ostorlab.auto_update import pypi_updater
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
        pypi_updater.PypiUpdater, "get_available_update"
    )

    result = click_testing.CliRunner().invoke(rootcli.rootcli, ["scan", "--help"])

    assert result.exit_code == 0, result.output
    get_update_mock.assert_not_called()


def testRootCli_whenAutoUpdateFindsANewVersion_installsItAndRestartsTheCommand(
    mocker: plugin.MockerFixture, installed_with_pip: None
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value="2.26.0"
    )
    install_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "install_version", return_value=True
    )
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    install_mock.assert_called_once_with(target_version="2.26.0")
    restart_mock.assert_called_once()


def testRootCli_whenAutoUpdateFindsNoNewVersion_runsTheCommandWithoutRestarting(
    mocker: plugin.MockerFixture, installed_with_pip: None
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value=None
    )
    install_mock = mocker.patch.object(pypi_updater.PypiUpdater, "install_version")
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    install_mock.assert_not_called()
    restart_mock.assert_not_called()


def testRootCli_whenAutoUpdateInstallFails_runsTheCommandWithoutRestarting(
    mocker: plugin.MockerFixture, installed_with_pip: None
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value="2.26.0"
    )
    mocker.patch.object(pypi_updater.PypiUpdater, "install_version", return_value=False)
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "Could not update oxo to 2.26.0" in result.output
    restart_mock.assert_not_called()


def testRootCli_whenAutoUpdateRunsInTheOfficialDockerImage_pullsTheLatestImageInsteadOfPip(
    mocker: plugin.MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", "true")
    mocker.patch.object(
        docker_updater, "is_running_in_docker_container", return_value=True
    )
    from_env_mock = mocker.patch("ostorlab.cli.rootcli.docker.from_env")
    current_container = mocker.MagicMock()
    current_container.labels = {}
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=current_container,
    )
    pull_mock = mocker.patch.object(
        docker_updater.DockerUpdater, "pull_latest_image", return_value=True
    )
    get_update_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update"
    )
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "Pulled the latest oxo image" in result.output
    pull_mock.assert_called_once_with()
    from_env_mock.return_value.close.assert_called_once_with()
    get_update_mock.assert_not_called()
    restart_mock.assert_not_called()


def testRootCli_whenAutoUpdateRunsInADockerComposeProject_skipsThePull(
    mocker: plugin.MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", "true")
    mocker.patch.object(
        docker_updater, "is_running_in_docker_container", return_value=True
    )
    from_env_mock = mocker.patch("ostorlab.cli.rootcli.docker.from_env")
    current_container = mocker.MagicMock()
    current_container.labels = {"com.docker.compose.project": "oxo"}
    mocker.patch.object(
        docker_updater.DockerUpdater,
        "current_container",
        new_callable=mocker.PropertyMock,
        return_value=current_container,
    )
    pull_mock = mocker.patch.object(docker_updater.DockerUpdater, "pull_latest_image")

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "cannot be updated, auto update is skipped" in result.output
    pull_mock.assert_not_called()
    from_env_mock.return_value.close.assert_called_once_with()


def testRootCli_whenAutoUpdateRunsInTheImageWithoutTheDockerSocket_skipsTheUpdateAndRunsTheCommand(
    mocker: plugin.MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", "true")
    mocker.patch.object(
        docker_updater, "is_running_in_docker_container", return_value=True
    )
    mocker.patch(
        "ostorlab.cli.rootcli.docker.from_env",
        side_effect=docker_errors.DockerException("no socket"),
    )
    get_update_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update"
    )

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert "Docker socket is not available" in result.output
    get_update_mock.assert_not_called()


@pytest.mark.parametrize(
    ("image_variable", "in_docker_container"), [("true", False), ("false", True)]
)
def testRootCli_whenImageVariableDoesNotMatchTheDockerDetection_skipsTheUpdate(
    mocker: plugin.MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    image_variable: str,
    in_docker_container: bool,
) -> None:
    monkeypatch.setenv("OXO_DOCKER_IMAGE", image_variable)
    mocker.patch.object(
        docker_updater,
        "is_running_in_docker_container",
        return_value=in_docker_container,
    )
    from_env_mock = mocker.patch("ostorlab.cli.rootcli.docker.from_env")
    get_update_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update"
    )

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert (
        "oxo runs neither in the official Docker image nor from PyPI" in result.output
    )
    from_env_mock.assert_not_called()
    get_update_mock.assert_not_called()


def testRootCli_whenNotInstalledByPipPipxOrUv_skipsTheUpdate(
    mocker: plugin.MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OXO_DOCKER_IMAGE", raising=False)
    mocker.patch.object(
        docker_updater, "is_running_in_docker_container", return_value=False
    )
    mocker.patch.object(pypi_updater, "get_package_installer", return_value=None)
    get_update_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update"
    )

    result = click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--auto-update", "scan", "--help"]
    )

    assert result.exit_code == 0, result.output
    assert (
        "oxo runs neither in the official Docker image nor from PyPI" in result.output
    )
    get_update_mock.assert_not_called()
