"""Replace a Docker container with the same container on the latest local image of its tag."""

import datetime
import logging
import time
from collections.abc import Callable
from typing import Any
from typing import cast

import click
import docker
from docker import errors as docker_errors
from docker import types as docker_types
from docker.models import containers

logger = logging.getLogger(__name__)

REPLACED_CONTAINER_NAME_SUFFIX = "-replaced"
CONTAINER_STOP_TIMEOUT = datetime.timedelta(seconds=30)
NEW_CONTAINER_START_DELAY = datetime.timedelta(seconds=10)
NETWORK_MODES_WITHOUT_ENDPOINTS = ("host", "none")
DEFAULT_NETWORK_MODES = ("", "default", "bridge")
DEFAULT_NETWORK = "bridge"


class ContainerReplacer:
    """Replace a container with the same container on the latest local image of its tag."""

    def __init__(self, docker_client: docker.DockerClient) -> None:
        self._docker_client = docker_client

    def replace_container(self, container_id: str) -> bool:
        """Replace a container with the same container on the latest local image of its tag.

        Returns:
            True if the container was replaced, False if it was restored.
        """
        old_container = self._docker_client.containers.get(container_id=container_id)
        container_name = str(old_container.name)
        old_image_id = str(old_container.attrs["Image"])
        create_arguments = self._get_create_arguments(
            container=old_container, image_id=old_image_id
        )
        networks = self._get_networks(container=old_container)

        old_container.rename(name=f"{container_name}{REPLACED_CONTAINER_NAME_SUFFIX}")
        old_container.stop(timeout=int(CONTAINER_STOP_TIMEOUT.total_seconds()))

        try:
            new_container = self._create_container(
                image=old_container.attrs["Config"]["Image"],
                name=container_name,
                create_arguments=create_arguments,
                networks=networks,
            )
        except docker_errors.DockerException:
            logger.exception("Could not create the new container, restoring it.")
            self._restore_container(
                old_container=old_container,
                old_image_id=old_image_id,
                container_name=container_name,
                create_arguments=create_arguments,
                networks=networks,
            )
            return False

        time.sleep(NEW_CONTAINER_START_DELAY.total_seconds())
        try:
            new_container.reload()
            new_container_status = str(new_container.status)
        except docker_errors.NotFound:
            new_container_status = "removed"
        if new_container_status != "running":
            logger.error(
                "The new container is %s, restoring the previous one.",
                new_container_status,
            )
            try:
                new_container.remove(force=True)
            except docker_errors.NotFound:
                logger.debug("The new container was already removed.")
            self._restore_container(
                old_container=old_container,
                old_image_id=old_image_id,
                container_name=container_name,
                create_arguments=create_arguments,
                networks=networks,
            )
            return False

        try:
            old_container.remove(force=True)
        except docker_errors.NotFound:
            logger.debug("The previous container was already removed.")
        logger.info("Container %s replaced.", container_name)
        return True

    def _get_create_arguments(
        self, container: containers.Container, image_id: str
    ) -> dict[str, Any]:
        """Return the arguments recreating the container, without the values of its image."""
        config = container.attrs["Config"]
        image_config = (
            self._docker_client.images.get(name=image_id).attrs.get("Config") or {}
        )
        image_environment = set(image_config.get("Env") or [])
        image_labels = image_config.get("Labels") or {}
        create_arguments: dict[str, Any] = {
            "environment": [
                variable
                for variable in config.get("Env") or []
                if variable not in image_environment
            ],
            "labels": {
                name: value
                for name, value in (config.get("Labels") or {}).items()
                if image_labels.get(name) != value
            },
            "host_config": container.attrs["HostConfig"],
            "tty": config.get("Tty", False),
            "stdin_open": config.get("OpenStdin", False),
        }
        for create_argument, config_key in (
            ("command", "Cmd"),
            ("entrypoint", "Entrypoint"),
            ("working_dir", "WorkingDir"),
            ("user", "User"),
            ("stop_signal", "StopSignal"),
            ("healthcheck", "Healthcheck"),
        ):
            if config.get(config_key) != image_config.get(config_key):
                create_arguments[create_argument] = config.get(config_key)
        if config.get("Hostname") != str(container.id)[:12]:
            create_arguments["hostname"] = config.get("Hostname")
        exposed_ports = config.get("ExposedPorts") or {}
        if len(exposed_ports) > 0:
            create_arguments["ports"] = list(exposed_ports)
        return create_arguments

    def _get_networks(
        self, container: containers.Container
    ) -> dict[str, dict[str, Any]]:
        """Return the networks of the container, with their aliases and addresses, keyed by network name."""
        network_mode = container.attrs["HostConfig"].get("NetworkMode", "")
        if (
            network_mode in NETWORK_MODES_WITHOUT_ENDPOINTS
            or network_mode.startswith("container:") is True
        ):
            return {}
        container_networks = container.attrs["NetworkSettings"].get("Networks") or {}
        networks = {}
        for network_name, endpoint in container_networks.items():
            ipam_config = endpoint.get("IPAMConfig") or {}
            networks[network_name] = {
                "aliases": [
                    alias
                    for alias in endpoint.get("Aliases") or []
                    if alias != str(container.id)[:12]
                ],
                "ipv4_address": ipam_config.get("IPv4Address"),
                "ipv6_address": ipam_config.get("IPv6Address"),
            }
        return networks

    def _create_container(
        self,
        image: str,
        name: str,
        create_arguments: dict[str, Any],
        networks: dict[str, dict[str, Any]],
    ) -> containers.Container:
        """Create and start a container, connected to the given networks."""
        network_mode = create_arguments["host_config"].get("NetworkMode", "")
        primary_network = (
            DEFAULT_NETWORK if network_mode in DEFAULT_NETWORK_MODES else network_mode
        )
        networking_config = None
        primary_endpoint = networks.get(primary_network)
        if primary_endpoint is not None and primary_network != DEFAULT_NETWORK:
            networking_config = cast(
                Callable[..., docker_types.NetworkingConfig],
                docker_types.NetworkingConfig,
            )(
                endpoints_config={
                    primary_network: docker_types.EndpointConfig(
                        version=self._docker_client.api.api_version,
                        aliases=primary_endpoint["aliases"] or None,
                        ipv4_address=primary_endpoint["ipv4_address"],
                        ipv6_address=primary_endpoint["ipv6_address"],
                    )
                }
            )
        response = self._docker_client.api.create_container(
            image=image,
            name=name,
            networking_config=networking_config,
            **create_arguments,
        )
        container_id = response["Id"]
        try:
            for network_name, endpoint in networks.items():
                if network_name == primary_network:
                    continue
                self._docker_client.api.connect_container_to_network(
                    container=container_id,
                    net_id=network_name,
                    aliases=endpoint["aliases"] or None,
                    ipv4_address=endpoint["ipv4_address"],
                    ipv6_address=endpoint["ipv6_address"],
                )
            new_container = self._docker_client.containers.get(
                container_id=container_id
            )
            new_container.start()
        except docker_errors.DockerException:
            try:
                self._docker_client.api.remove_container(
                    container=container_id, force=True
                )
            except docker_errors.DockerException:
                logger.exception("Could not remove the container %s.", container_id)
            raise
        return new_container

    def _restore_container(
        self,
        old_container: containers.Container,
        old_image_id: str,
        container_name: str,
        create_arguments: dict[str, Any],
        networks: dict[str, dict[str, Any]],
    ) -> None:
        """Restart the replaced container, or recreate it on its old image when it was removed."""
        try:
            old_container.rename(name=container_name)
            old_container.start()
            return
        except docker_errors.NotFound:
            logger.info("The previous container was removed, recreating it.")
        self._create_container(
            image=old_image_id,
            name=container_name,
            create_arguments=create_arguments,
            networks=networks,
        )


@click.command()
@click.option("--container-id", required=True, help="Id of the container to replace.")
def main(container_id: str) -> None:
    """Replace a container with the same container on the latest local image of its tag."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    replacer = ContainerReplacer(docker_client=docker.from_env())
    if replacer.replace_container(container_id=container_id) is False:
        raise click.exceptions.Exit(1)


if __name__ == "__main__":
    main()
