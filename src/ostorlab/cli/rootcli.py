"""This module is the entry point for OXO CLI."""

import json
import logging
from collections.abc import Callable
from typing import Any
from typing import cast

import click
import docker
from docker import errors as docker_errors

from ostorlab import configuration_manager
from ostorlab.auto_update import docker_updater
from ostorlab.auto_update import pypi_updater
from ostorlab.cli import console as cli_console
from ostorlab.cli import types as cli_types

logger = logging.getLogger("CLI")
console = cli_console.Console()

# Namespaces of oxo's own loggers. Raising every registered logger instead buries the output: SQLAlchemy echoes
# each statement and PRAGMA at INFO, and the HTTP clients log a line per request.
OXO_LOGGERS = ("ostorlab", "CLI")
SCANNER_COMMAND = "scanner"


def _set_loggers_level(level: int) -> None:
    """Raise the verbosity of oxo's own loggers, leaving third-party ones at their configured level.

    Args:
        level: The logging level to apply.
    """
    for name in list(logging.root.manager.loggerDict):
        if name.startswith(OXO_LOGGERS) is False:
            continue
        logging.getLogger(name).setLevel(level)


def _update_docker_image() -> None:
    """Pull the latest image of the official ostorlab/oxo Docker image tag."""
    try:
        docker_client = docker.from_env()
    except docker_errors.DockerException:
        console.warning(
            text="The Docker socket is not available in the oxo container, auto update is skipped."
        )
        return
    try:
        updater = docker_updater.DockerUpdater(docker_client=docker_client)
        if updater.can_update_current_container() is False:
            console.warning(
                text="The oxo container cannot be updated, auto update is skipped."
            )
            return
        # Only pull: running the command on the new image needs a new container, detached from the user's `docker run`.
        if updater.pull_latest_image() is True:
            console.success(text="Pulled the latest oxo image, the next run uses it.")
    finally:
        docker_client.close()


def _update_pypi_package(package_installer: pypi_updater.PackageInstaller) -> None:
    """Update to the latest ostorlab version (oxo tool) on PyPI and restart the command on it."""
    updater = pypi_updater.PypiUpdater(package_installer=package_installer)
    latest_version = updater.get_available_update()
    if latest_version is None:
        return
    console.info(text=f"Updating oxo to {latest_version}.")
    if updater.install_version(target_version=latest_version) is False:
        console.error(
            text=f"Could not update oxo to {latest_version}, running the command on the current version."
        )
        return
    console.success(text=f"oxo updated to {latest_version}, restarting the command.")
    updater.restart()


def _update_oxo() -> None:
    """Update oxo with the method it was installed with."""
    in_official_docker_image = docker_updater.is_running_in_official_docker_image()
    in_docker_container = docker_updater.is_running_in_docker_container()
    if in_official_docker_image is True and in_docker_container is True:
        _update_docker_image()
        return
    if in_official_docker_image is False and in_docker_container is False:
        package_installer = pypi_updater.get_package_installer()
        if package_installer is not None:
            _update_pypi_package(package_installer=package_installer)
            return
    console.warning(
        text="oxo runs neither in the official Docker image nor from PyPI with pip, pipx or uv, auto update is skipped."
    )


@click.group()
@click.pass_context
@click.version_option()
@click.option("--api-key", help="API key to login to the platform.", required=False)
@click.option("--proxy", "-X", help="Proxy to route HTTPS requests through.")
@click.option(
    "--tlsverify/--no-tlsverify",
    help="Control TLS server certificate verification.",
    default=True,
)
@click.option("-d", "--debug/--no-debug", help="Enable debug mode", default=False)
@click.option("-v", "--verbose/--no-verbose", help="Enable verbose mode", default=False)
@click.option(
    "--gcp-logging-credential",
    type=click.Path(exists=True),
    help="Path to GCP logging JSON credential file.",
    required=False,
)
@click.option(
    "--auto-update/--no-auto-update",
    help="Update oxo to the latest version on PyPI.",
    default=False,
)
def rootcli(
    ctx: click.core.Context,
    proxy: str | None = None,
    tlsverify: bool | None = True,
    debug: bool = False,
    verbose: bool = False,
    api_key: str | None = None,
    gcp_logging_credential: str | None = None,
    auto_update: bool = False,
) -> None:
    """Oxo is an open-source project to help automate security testing.\n
    Oxo standardizes interoperability between tools in a consistent, scalable, and performant way.
    """
    ctx.obj = {}
    ctx.obj["proxy"] = proxy
    ctx.obj["tlsverify"] = tlsverify
    ctx.obj["api_key"] = api_key
    ctx.obj["auto_update"] = auto_update
    # Configuration is a singleton class. One initiated with the provided API key, others will make use of it.
    conf_manager = configuration_manager.ConfigurationManager()
    conf_manager.api_key = api_key
    ctx.obj["config_manager"] = conf_manager

    if verbose is True:
        _set_loggers_level(logging.INFO)
    if debug is True:
        _set_loggers_level(logging.DEBUG)
    if auto_update is True and ctx.invoked_subcommand != SCANNER_COMMAND:
        _update_oxo()
    if gcp_logging_credential is not None:
        try:
            import google.cloud.logging
            from google.oauth2 import service_account

            with open(gcp_logging_credential, "r", encoding="utf-8") as source:
                content = source.read()
                info = json.loads(content)

            credentials = cast(
                Callable[[dict[str, Any]], object],
                service_account.Credentials.from_service_account_info,
            )(info)
            client = cast(
                cli_types.CloudLoggingClientFactory, google.cloud.logging.Client
            )(credentials=credentials)
            client.setup_logging()
            ctx.obj["gcp_logging_credential"] = content
        except ImportError:
            logger.error(
                "Could not import Google Cloud Logging, install it with `pip install 'ostorlab[google-cloud-logging]'"
            )
