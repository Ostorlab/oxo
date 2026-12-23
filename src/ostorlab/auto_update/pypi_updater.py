"""Update the installed ostorlab package (oxo tool) to the latest version published on PyPI."""

import enum
import importlib
import logging
import os
import shutil
import subprocess
import sys
from importlib import metadata
from typing import Any
from typing import NoReturn

import httpx
from packaging import requirements
from packaging import specifiers
from packaging import version

from ostorlab.utils import version as version_definition

logger = logging.getLogger(__name__)

PACKAGE_NAME = "ostorlab"
PYPI_PACKAGE_URL = f"https://pypi.org/pypi/{PACKAGE_NAME}/json"
PYPI_REQUEST_TIMEOUT_SECONDS = 20.0
INSTALL_TIMEOUT_SECONDS = 600
DIRECT_URL_FILE = "direct_url.json"
INSTALLER_FILE = "INSTALLER"
PIPX_METADATA_FILE = "pipx_metadata.json"
UV_TOOL_RECEIPT_FILE = "uv-receipt.toml"
PIP = "pip"
PIPX = "pipx"
UV = "uv"


@enum.unique
class PackageInstaller(enum.Enum):
    """Tool that installed the ostorlab package (oxo tool) from PyPI."""

    PIP = "pip"
    PIPX = "pipx"
    UV_PIP = "uv pip"
    UV_TOOL = "uv tool"


def get_package_installer() -> PackageInstaller | None:
    """Return the tool that installed the ostorlab package (oxo tool) from PyPI."""
    try:
        distribution = metadata.distribution(distribution_name=PACKAGE_NAME)
    except metadata.PackageNotFoundError:
        logger.debug("oxo package metadata not found.")
        return None
    if distribution.read_text(filename=DIRECT_URL_FILE) is not None:
        logger.debug("oxo is installed from a local path or a URL, not from PyPI.")
        return None
    installer = (distribution.read_text(filename=INSTALLER_FILE) or "").strip()
    in_pipx_environment = os.path.exists(os.path.join(sys.prefix, PIPX_METADATA_FILE))
    in_uv_tool_environment = os.path.exists(
        os.path.join(sys.prefix, UV_TOOL_RECEIPT_FILE)
    )
    in_tool_environment = in_pipx_environment is True or in_uv_tool_environment is True
    if installer == PIP and in_tool_environment is False:
        return PackageInstaller.PIP
    if in_pipx_environment is True:
        return PackageInstaller.PIPX
    if installer == UV and in_tool_environment is False:
        return PackageInstaller.UV_PIP
    if in_uv_tool_environment is True:
        return PackageInstaller.UV_TOOL
    logger.debug("oxo is installed by %r, which is not supported.", installer)
    return None


class PypiUpdater:
    """Update the installed ostorlab package (oxo tool) to the latest version published on PyPI."""

    def __init__(self, package_installer: PackageInstaller) -> None:
        self._package_installer = package_installer
        self._python_version = self._get_python_version()

    def get_available_update(self) -> str | None:
        """Return the latest ostorlab version (oxo tool) on PyPI when it is newer than the installed one, None otherwise."""
        installed_version = self._get_installed_version()
        if installed_version is None:
            logger.debug("oxo package metadata not found, skipping the update.")
            return None
        latest_version = self._get_latest_version()
        if latest_version is None:
            return None
        if (
            self._is_newer_version(
                latest_version=latest_version, installed_version=installed_version
            )
            is False
        ):
            logger.debug("oxo %s is up to date.", installed_version)
            return None
        return latest_version

    def install_version(self, target_version: str) -> bool:
        """Install the given oxo version in the running interpreter, keeping the installed extras.

        Args:
            target_version: The oxo version to install.

        Returns:
            True if the version or a newer one is installed, False otherwise.
        """
        command = self._get_install_command(target_version=target_version)
        if command is None:
            return False
        logger.info(
            "Installing oxo %s with %s.", target_version, self._package_installer.value
        )
        try:
            result = subprocess.run(
                args=command,
                capture_output=True,
                text=True,
                check=False,
                timeout=INSTALL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            logger.error("Could not update oxo to %s: %s", target_version, e)
            return False
        if result.returncode != 0:
            logger.error(
                "Could not update oxo to %s: %s", target_version, result.stderr.strip()
            )
            return False

        installed_version = self._get_installed_version()
        if installed_version is None or (
            installed_version != target_version
            and self._is_newer_version(
                latest_version=installed_version, installed_version=target_version
            )
            is False
        ):
            logger.error(
                "%s succeeded but oxo %s is the installed version, expected %s or newer.",
                self._package_installer.value,
                installed_version,
                target_version,
            )
            return False
        return True

    def update_and_restart(self) -> bool:
        """Install the latest ostorlab version (oxo tool) on PyPI and restart the running command on it.

        Returns:
            False when there is no newer version or it could not be installed; the process is restarted otherwise.
        """
        latest_version = self.get_available_update()
        if latest_version is None:
            return False
        logger.info("Updating oxo to %s.", latest_version)
        if self.install_version(target_version=latest_version) is False:
            return False
        logger.info("oxo %s installed, restarting on it.", latest_version)
        self.restart()

    def restart(self) -> NoReturn:
        """Replace the running process with a new one running the same command on the installed oxo version."""
        logging.shutdown()
        os.execv(sys.executable, [sys.executable, *sys.argv])

    def _get_install_command(self, target_version: str) -> list[str] | None:
        """Return the command installing the given oxo version, or the latest one for pipx and uv tool."""
        if self._package_installer == PackageInstaller.PIP:
            return [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--upgrade",
                self._build_package_specifier(
                    target_version=target_version, extras=self._get_installed_extras()
                ),
            ]
        if self._package_installer == PackageInstaller.UV_PIP:
            uv_path = self._get_executable_path(name=UV)
            if uv_path is None:
                return None
            return [
                uv_path,
                "pip",
                "install",
                "--python",
                sys.executable,
                "--upgrade",
                self._build_package_specifier(
                    target_version=target_version, extras=self._get_installed_extras()
                ),
            ]
        if self._package_installer == PackageInstaller.PIPX:
            pipx_path = self._get_executable_path(name=PIPX)
            if pipx_path is None:
                return None
            return [pipx_path, "upgrade", PACKAGE_NAME]
        uv_path = self._get_executable_path(name=UV)
        if uv_path is None:
            return None
        return [uv_path, "tool", "upgrade", PACKAGE_NAME]

    def _get_executable_path(self, name: str) -> str | None:
        """Return the path of the executable found in the PATH, None if it is not found."""
        executable_path = shutil.which(name)
        if executable_path is None:
            logger.error("Could not update oxo: %s is not found in the PATH.", name)
        return executable_path

    def _get_installed_version(self) -> str | None:
        """Return the installed oxo version, None if the package metadata is missing."""
        importlib.invalidate_caches()
        try:
            return metadata.version(distribution_name=PACKAGE_NAME)
        except metadata.PackageNotFoundError:
            return None

    def _get_latest_version(self) -> str | None:
        """Return the latest ostorlab version (oxo tool) on PyPI that supports the running Python, None if there is none."""
        try:
            response = httpx.get(
                url=PYPI_PACKAGE_URL, timeout=PYPI_REQUEST_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            releases = response.json()["releases"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            logger.warning("Could not fetch the oxo releases: %s", e)
            return None
        if isinstance(releases, dict) is False:
            return None

        numeric_versions: list[str] = [
            release_version
            for release_version in releases
            if self._is_plain_version(release_version=release_version) is True
        ]
        ordered_versions = sorted(numeric_versions, key=version.Version, reverse=True)

        for release_version in ordered_versions:
            if self._supports_python(files=releases[release_version]) is True:
                return release_version

        logger.warning("No oxo release supports Python %s.", self._python_version)
        return None

    def _is_plain_version(self, release_version: str) -> bool:
        """Whether the release version is made of digits and dots only."""
        try:
            parsed_version = version.Version(release_version)
        except version.InvalidVersion:
            return False
        return (
            parsed_version.is_prerelease is False
            and parsed_version.is_postrelease is False
            and parsed_version.epoch == 0
            and parsed_version.local is None
            and str(parsed_version) == release_version
        )

    def _get_python_version(self) -> str:
        """Return the version of the running Python, as `major.minor.micro`."""
        return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"

    def _supports_python(self, files: list[dict[str, Any]]) -> bool:
        """Whether the release is not yanked and one of its files can be installed on the running Python."""
        for release_file in files:
            if release_file.get("yanked") is True:
                return False
            requires_python = release_file.get("requires_python")
            if requires_python is None or requires_python == "":
                continue
            try:
                if (
                    specifiers.SpecifierSet(specifiers=requires_python).contains(
                        item=self._python_version
                    )
                    is True
                ):
                    return True
            except specifiers.InvalidSpecifier:
                continue
        return False

    def _is_newer_version(self, latest_version: str, installed_version: str) -> bool:
        try:
            return version_definition.Version(
                version=latest_version
            ) > version_definition.Version(version=installed_version)
        except ValueError:
            logger.debug(
                "Cannot compare versions %s and %s.", latest_version, installed_version
            )
            return False

    def _is_distribution_installed(self, name: str) -> bool:
        """Whether a distribution is installed in the running interpreter."""
        try:
            metadata.version(distribution_name=name)
        except metadata.PackageNotFoundError:
            return False
        return True

    def _get_installed_extras(self) -> list[str]:
        """Return the oxo extras whose dependencies are all installed.

        pip does not record the extras requested at install time, so they are inferred from the installed
        distributions.

        Returns:
            The sorted names of the installed extras.
        """
        try:
            distribution = metadata.distribution(distribution_name=PACKAGE_NAME)
        except metadata.PackageNotFoundError:
            return []

        try:
            package_requirements = [
                requirements.Requirement(requirement_string=requirement)
                for requirement in distribution.requires or []
            ]
        except requirements.InvalidRequirement as e:
            logger.warning(
                "Could not parse the ostorlab requirements, updating without extras: %s",
                e,
            )
            return []

        installed_extras = []
        for extra in distribution.metadata.get_all(name="Provides-Extra") or []:
            extra_requirements = [
                requirement
                for requirement in package_requirements
                if requirement.marker is not None
                and requirement.marker.evaluate(environment={"extra": extra}) is True
                and requirement.marker.evaluate(environment={"extra": ""}) is False
            ]
            if len(extra_requirements) == 0:
                continue
            if (
                all(
                    self._is_distribution_installed(name=requirement.name)
                    for requirement in extra_requirements
                )
                is True
            ):
                installed_extras.append(extra)
        return sorted(installed_extras)

    def _build_package_specifier(self, target_version: str, extras: list[str]) -> str:
        """Return the requirement specifier installing the given oxo version with the given extras."""
        if len(extras) == 0:
            return f"{PACKAGE_NAME}=={target_version}"
        return f"{PACKAGE_NAME}[{','.join(extras)}]=={target_version}"
