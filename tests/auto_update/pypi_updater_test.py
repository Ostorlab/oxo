"""Unit tests for the oxo PyPI updater."""

import pathlib
import subprocess
import sys
from importlib import metadata

import pytest
from pytest_httpx import HTTPXMock
from pytest_mock import plugin

from ostorlab.auto_update import pypi_updater


@pytest.mark.parametrize(
    ("installer", "environment_file", "expected_installer"),
    [
        ("pip\n", "pyvenv.cfg", pypi_updater.PackageInstaller.PIP),
        ("pip\n", "pipx_metadata.json", pypi_updater.PackageInstaller.PIPX),
        ("uv\n", "pipx_metadata.json", pypi_updater.PackageInstaller.PIPX),
        ("uv\n", "pyvenv.cfg", pypi_updater.PackageInstaller.UV_PIP),
        ("uv\n", "uv-receipt.toml", pypi_updater.PackageInstaller.UV_TOOL),
        ("conda\n", "pyvenv.cfg", None),
        (None, "pyvenv.cfg", None),
    ],
)
def testGetPackageInstaller_whenInstalledFromAPackageIndex_returnsTheToolThatInstalledIt(
    mocker: plugin.MockerFixture,
    tmp_path: pathlib.Path,
    installer: str | None,
    environment_file: str,
    expected_installer: pypi_updater.PackageInstaller | None,
) -> None:
    (tmp_path / environment_file).touch()
    mocker.patch.object(sys, "prefix", str(tmp_path))
    distribution = mocker.MagicMock()
    distribution.read_text.side_effect = [None, installer]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )

    package_installer = pypi_updater.get_package_installer()

    assert package_installer == expected_installer


def testGetPackageInstaller_whenInstalledFromALocalPathOrAUrl_returnsNone(
    mocker: plugin.MockerFixture,
) -> None:
    distribution = mocker.MagicMock()
    distribution.read_text.side_effect = [
        '{"url": "file:///src/oxo", "dir_info": {"editable": true}}',
        "pip\n",
    ]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )

    assert pypi_updater.get_package_installer() is None


def testGetPackageInstaller_whenPackageIsNotInstalled_returnsNone(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )

    assert pypi_updater.get_package_installer() is None


def testGetAvailableUpdate_whenNewerVersionIsPublished_returnsIt(
    installed_version: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={"releases": {"2.26.0": [{"requires_python": ">=3.9", "yanked": False}]}},
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.26.0"


@pytest.mark.parametrize("latest", ["2.25.15", "2.25.14"])
def testGetAvailableUpdate_whenInstalledVersionIsLatestOrNewer_returnsNone(
    installed_version: None, httpx_mock: HTTPXMock, latest: str
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={"releases": {latest: [{"requires_python": ">=3.9", "yanked": False}]}},
    )

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


def testGetAvailableUpdate_whenPyPiIsUnreachable_returnsNone(
    installed_version: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(url=pypi_updater.PYPI_PACKAGE_URL, status_code=503)

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


def testGetAvailableUpdate_whenInstalledVersionIsNotSemantic_returnsNone(
    httpx_mock: HTTPXMock, mocker: plugin.MockerFixture
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version",
        return_value="2.25.15.dev3",
    )
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={"releases": {"2.26.0": [{"requires_python": ">=3.9", "yanked": False}]}},
    )

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


def testGetAvailableUpdate_whenPackageIsNotInstalled_returnsNone(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


def testGetAvailableUpdate_whenNewestReleaseDropsThePython_returnsTheNewestSupportingIt(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "3.0.0": [{"requires_python": ">=3.13", "yanked": False}],
                "2.30.1": [{"requires_python": ">=3.11", "yanked": False}],
                "2.30.0": [{"requires_python": ">=3.11", "yanked": False}],
                "2.26.0": [{"requires_python": ">=3.13", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.30.1"


def testGetAvailableUpdate_whenVersionsSortDifferentlyAsStrings_returnsTheHighestNumber(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "2.99.0": [{"requires_python": ">=3.11", "yanked": False}],
                "2.100.0": [{"requires_python": ">=3.11", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.100.0"


def testGetAvailableUpdate_whenReleaseIsYanked_skipsIt(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "2.27.0": [{"requires_python": ">=3.11", "yanked": True}],
                "2.26.0": [{"requires_python": ">=3.11", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.26.0"


def testGetAvailableUpdate_whenOneFileOfAReleaseIsYanked_skipsTheRelease(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "2.27.0": [
                    {"requires_python": ">=3.11", "yanked": True},
                    {"requires_python": ">=3.11", "yanked": False},
                ],
                "2.26.0": [{"requires_python": ">=3.11", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.26.0"


def testGetAvailableUpdate_whenReleaseHasNoRequiresPython_skipsIt(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "3.0.0": [{"requires_python": ">=3.13", "yanked": False}],
                "2.27.0": [{"requires_python": None, "yanked": False}],
                "2.26.0": [{"requires_python": ">=3.9", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.26.0"


@pytest.mark.parametrize(
    "ignored_version",
    [
        "3.0.0rc1",
        "3.0.0.post1",
        "3.0.0.dev0",
        "3.0.0-rc1",
        "v3.0.0",
        "1!3.0.0",
        "3.0.0+abc",
        "post1.0.0",
    ],
)
def testGetAvailableUpdate_whenVersionIsNotOnlyDigitsAndDots_ignoresIt(
    installed_version: None,
    python_312: None,
    httpx_mock: HTTPXMock,
    ignored_version: str,
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                ignored_version: [{"requires_python": ">=3.11", "yanked": False}],
                "2.26.0": [{"requires_python": ">=3.11", "yanked": False}],
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == "2.26.0"


def testGetAvailableUpdate_whenNoReleaseSupportsThePython_returnsNone(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={"releases": {"3.0.0": [{"requires_python": ">=3.13", "yanked": False}]}},
    )

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


def testGetAvailableUpdate_whenNewestSupportingReleaseIsInstalled_returnsNone(
    installed_version: None, python_312: None, httpx_mock: HTTPXMock
) -> None:
    """ostorlab 2.25.15 on Python 3.12 is up to date when every newer release requires Python 3.13."""
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "2.26.0": [{"requires_python": ">=3.13", "yanked": False}],
                "2.25.15": [{"requires_python": ">=3.12", "yanked": False}],
            }
        },
    )

    assert (
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).get_available_update()
        is None
    )


@pytest.mark.parametrize(
    ("minor_offset", "expected_latest"), [(0, "2.26.0"), (1, None)]
)
def testGetAvailableUpdate_always_checksTheRunningPythonVersion(
    installed_version: None,
    httpx_mock: HTTPXMock,
    minor_offset: int,
    expected_latest: str | None,
) -> None:
    requires_python = (
        f">={sys.version_info.major}.{sys.version_info.minor + minor_offset}"
    )
    httpx_mock.add_response(
        url=pypi_updater.PYPI_PACKAGE_URL,
        json={
            "releases": {
                "2.26.0": [{"requires_python": requires_python, "yanked": False}]
            }
        },
    )

    latest = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).get_available_update()

    assert latest == expected_latest


def testInstallVersion_whenPipSucceeds_installsTheVersionWithTheExtras(
    mocker: plugin.MockerFixture,
) -> None:
    distribution = mocker.MagicMock()
    distribution.requires = [
        'pydantic-ai; extra == "agent"',
        'python-daemon; extra == "scanner"',
    ]
    distribution.metadata.get_all.return_value = ["agent", "scanner"]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.26.0"
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert installed is True
    assert run_mock.call_args.kwargs["args"] == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "ostorlab[agent,scanner]==2.26.0",
    ]
    assert run_mock.call_args.kwargs["timeout"] == pypi_updater.INSTALL_TIMEOUT_SECONDS


def testInstallVersion_whenOnlySomeDependenciesOfAnExtraAreInstalled_doesNotKeepThatExtra(
    mocker: plugin.MockerFixture,
) -> None:
    distribution = mocker.MagicMock()
    distribution.requires = [
        "httpx",
        'pydantic-ai; extra == "agent"',
        'anthropic<1.0.0; extra == "agent"',
        'python-daemon; extra == "scanner"',
        'flask; extra == "serve"',
        'uvicorn; extra == "serve"',
    ]
    distribution.metadata.get_all.return_value = ["agent", "scanner", "serve"]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version",
        side_effect=[
            "1.0.0",
            "1.0.0",
            "1.0.0",
            "1.0.0",
            metadata.PackageNotFoundError("uvicorn"),
            "2.26.0",
        ],
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert run_mock.call_args.kwargs["args"][-1] == "ostorlab[agent,scanner]==2.26.0"


def testInstallVersion_whenRequirementOnlyHasAnEnvironmentMarker_doesNotCountItForEveryExtra(
    mocker: plugin.MockerFixture,
) -> None:
    """A base dependency limited to some platforms belongs to no extra."""
    distribution = mocker.MagicMock()
    distribution.requires = [
        'pywin32; sys_platform == "win32" or sys_platform != "win32"',
        'python-daemon; extra == "scanner"',
    ]
    distribution.metadata.get_all.return_value = ["scanner"]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.26.0"
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert run_mock.call_args.kwargs["args"][-1] == "ostorlab[scanner]==2.26.0"


def testInstallVersion_whenPackageMetadataIsMissing_installsWithoutExtras(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.26.0"
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert run_mock.call_args.kwargs["args"][-1] == "ostorlab==2.26.0"


def testInstallVersion_whenPipFails_returnsFalse(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=1, stderr="permission denied"
        ),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert installed is False


@pytest.mark.parametrize(
    ("package_installer", "executable_path", "expected_command"),
    [
        (
            pypi_updater.PackageInstaller.UV_PIP,
            "/usr/bin/uv",
            [
                "/usr/bin/uv",
                "pip",
                "install",
                "--python",
                sys.executable,
                "--upgrade",
                "ostorlab==2.26.0",
            ],
        ),
        (
            pypi_updater.PackageInstaller.PIPX,
            "/usr/bin/pipx",
            ["/usr/bin/pipx", "upgrade", "ostorlab"],
        ),
        (
            pypi_updater.PackageInstaller.UV_TOOL,
            "/usr/bin/uv",
            ["/usr/bin/uv", "tool", "upgrade", "ostorlab"],
        ),
    ],
)
def testInstallVersion_whenInstalledByAnotherTool_installsWithThatTool(
    mocker: plugin.MockerFixture,
    package_installer: pypi_updater.PackageInstaller,
    executable_path: str,
    expected_command: list[str],
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.26.0"
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.shutil.which", return_value=executable_path
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=package_installer
    ).install_version(target_version="2.26.0")

    assert installed is True
    assert run_mock.call_args.kwargs["args"] == expected_command


@pytest.mark.parametrize(
    "package_installer",
    [
        pypi_updater.PackageInstaller.PIPX,
        pypi_updater.PackageInstaller.UV_PIP,
        pypi_updater.PackageInstaller.UV_TOOL,
    ],
)
def testInstallVersion_whenTheInstallerIsNotInThePath_returnsFalseWithoutRunningIt(
    mocker: plugin.MockerFixture, package_installer: pypi_updater.PackageInstaller
) -> None:
    mocker.patch("ostorlab.auto_update.pypi_updater.shutil.which", return_value=None)
    run_mock = mocker.patch("ostorlab.auto_update.pypi_updater.subprocess.run")

    installed = pypi_updater.PypiUpdater(
        package_installer=package_installer
    ).install_version(target_version="2.26.0")

    assert installed is False
    run_mock.assert_not_called()


def testInstallVersion_whenPipTimesOut_returnsFalse(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="pip", timeout=600),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert installed is False


def testInstallVersion_whenPipSucceedsButVersionIsUnchanged_returnsFalse(
    installed_version: None, mocker: plugin.MockerFixture
) -> None:
    """A pip install that does not change the installed version must not restart the scanner in a loop."""
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        side_effect=metadata.PackageNotFoundError("ostorlab"),
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert installed is False


def testInstallVersion_whenTheToolInstallsANewerVersion_returnsTrue(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.27.0"
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.shutil.which", return_value="/usr/bin/pipx"
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIPX
    ).install_version(target_version="2.26.0")

    assert installed is True


def testRestart_always_reExecutesTheSameCommandWithTheSameInterpreter(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(sys, "argv", ["/usr/bin/oxo", "scanner", "--scanner-id=1"])
    mocker.patch("ostorlab.auto_update.pypi_updater.logging.shutdown")
    execv_mock = mocker.patch("ostorlab.auto_update.pypi_updater.os.execv")

    pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).restart()

    execv_mock.assert_called_once_with(
        sys.executable, [sys.executable, "/usr/bin/oxo", "scanner", "--scanner-id=1"]
    )


def testInstallVersion_whenInstalledRequirementIsInvalid_installsWithoutExtras(
    mocker: plugin.MockerFixture,
) -> None:
    """A corrupted requirement in the installed metadata must not stop the update, nor the scanner running it."""
    distribution = mocker.MagicMock()
    distribution.requires = [
        'python-daemon; extra == "scanner"',
        "not a ( valid requirement",
    ]
    distribution.metadata.get_all.return_value = ["scanner"]
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.distribution",
        return_value=distribution,
    )
    mocker.patch(
        "ostorlab.auto_update.pypi_updater.metadata.version", return_value="2.26.0"
    )
    run_mock = mocker.patch(
        "ostorlab.auto_update.pypi_updater.subprocess.run",
        return_value=subprocess.CompletedProcess(args=[], returncode=0, stderr=""),
    )

    installed = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).install_version(target_version="2.26.0")

    assert installed is True
    assert run_mock.call_args.kwargs["args"][-1] == "ostorlab==2.26.0"


def testUpdateAndRestart_whenANewerVersionIsInstalled_restartsOnIt(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value="2.26.0"
    )
    install_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "install_version", return_value=True
    )
    restart_mock = mocker.patch.object(
        pypi_updater.PypiUpdater, "restart", side_effect=SystemExit
    )

    with pytest.raises(SystemExit):
        pypi_updater.PypiUpdater(
            package_installer=pypi_updater.PackageInstaller.PIP
        ).update_and_restart()

    install_mock.assert_called_once_with(target_version="2.26.0")
    restart_mock.assert_called_once()


def testUpdateAndRestart_whenThereIsNoNewerVersion_returnsFalseWithoutInstalling(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value=None
    )
    install_mock = mocker.patch.object(pypi_updater.PypiUpdater, "install_version")
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    updated = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).update_and_restart()

    assert updated is False
    install_mock.assert_not_called()
    restart_mock.assert_not_called()


def testUpdateAndRestart_whenInstallFails_returnsFalseWithoutRestarting(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch.object(
        pypi_updater.PypiUpdater, "get_available_update", return_value="2.26.0"
    )
    mocker.patch.object(pypi_updater.PypiUpdater, "install_version", return_value=False)
    restart_mock = mocker.patch.object(pypi_updater.PypiUpdater, "restart")

    updated = pypi_updater.PypiUpdater(
        package_installer=pypi_updater.PackageInstaller.PIP
    ).update_and_restart()

    assert updated is False
    restart_mock.assert_not_called()
