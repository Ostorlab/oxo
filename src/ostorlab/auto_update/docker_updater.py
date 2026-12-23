"""Update oxo running in the official ostorlab/oxo Docker image to the latest image of the same tag."""

import datetime
import functools
import logging
import os
import re
import time
from collections.abc import Callable
from importlib import resources
from typing import Any
from typing import cast

import docker
from docker import errors as docker_errors
from docker import utils as docker_utils
from docker.models import containers
from docker.models import services

logger = logging.getLogger(__name__)

OFFICIAL_DOCKER_IMAGE_ENVIRONMENT_VARIABLE = "OXO_DOCKER_IMAGE"
DOCKER_ENVIRONMENT_FILE = "/.dockerenv"
MOUNTINFO_FILE = "/proc/self/mountinfo"
CONTAINER_ID_PATTERN = re.compile(r"/containers/([0-9a-f]{64})/hostname /etc/hostname ")
DOCKER_SOCKET_PATH = "/var/run/docker.sock"
SWARM_SERVICE_ID_LABEL = "com.docker.swarm.service.id"
COMPOSE_LABEL_PREFIX = "com.docker.compose."
REPLACE_CONTAINER_SCRIPT_PACKAGE = "ostorlab.auto_update.scripts"
REPLACE_CONTAINER_SCRIPT = "replace_container.py"
HELPER_PYTHON = "python"
DEFAULT_TAG = "latest"
CONTAINER_REPLACEMENT_WAIT = datetime.timedelta(minutes=2)


def is_running_in_official_docker_image() -> bool:
    """Whether oxo runs in the official ostorlab/oxo Docker image."""
    return os.environ.get(OFFICIAL_DOCKER_IMAGE_ENVIRONMENT_VARIABLE) == "true"


def is_running_in_docker_container() -> bool:
    """Whether oxo runs in a Docker container."""
    return os.path.exists(DOCKER_ENVIRONMENT_FILE)


class DockerUpdater:
    """Update the container running oxo to the latest image of the tag it was started from."""

    def __init__(self, docker_client: docker.DockerClient) -> None:
        self._docker_client = docker_client

    @functools.cached_property
    def current_container(self) -> containers.Container | None:
        """The container running this process, None when it cannot be found through the Docker socket."""
        container_id = self._get_current_container_id()
        if container_id is None:
            logger.warning("Could not find the id of the container running oxo.")
            return None
        try:
            return self._docker_client.containers.get(container_id=container_id)
        except docker_errors.DockerException as e:
            logger.warning("Could not find the container running oxo: %s", e)
            return None

    def can_update_current_container(self) -> bool:
        """Whether the container running oxo is found through the Docker socket and not started by Docker Compose."""
        container = self.current_container
        if container is None:
            return False
        if (
            any(label.startswith(COMPOSE_LABEL_PREFIX) for label in container.labels)
            is True
        ):
            logger.warning("oxo runs in a Docker Compose, skip updating.")
            return False
        return True

    def pull_latest_image(self) -> bool:
        """Pull the latest image of the tag the container running oxo was started from."""
        container = self.current_container
        if container is None:
            return False
        return self._pull_latest_image(container=container)

    def update_current_container(self) -> bool:
        """Update the container running oxo to the latest image of its tag.

        Returns:
            True if the Swarm service was updated, False otherwise.
        """
        container = self.current_container
        if container is None:
            return False
        service_id = container.labels.get(SWARM_SERVICE_ID_LABEL)
        if service_id is not None:
            return self._update_service(service_id=service_id)
        if self._pull_latest_image(container=container) is True:
            return self._start_replacement(container=container)
        return False

    def _get_current_container_id(self) -> str | None:
        """Return the id of the container running this process from its /etc/hostname mount, None if not found."""
        try:
            with open(MOUNTINFO_FILE, encoding="utf-8") as mountinfo_file:
                mountinfo = mountinfo_file.read()
        except OSError as e:
            logger.warning("Could not read %s: %s", MOUNTINFO_FILE, e)
            return None
        match = CONTAINER_ID_PATTERN.search(mountinfo)
        if match is None:
            return None
        return match.group(1)

    def _get_tagged_reference(self, image_reference: str) -> tuple[str, str] | None:
        """Return the repository and tag of an image reference, None when it is pinned to a digest or an image id."""
        if image_reference.startswith("sha256:") is True or "@" in image_reference:
            return None
        repository, tag = docker_utils.parse_repository_tag(repo_name=image_reference)
        return repository, tag or DEFAULT_TAG

    def _pull_latest_image(self, container: containers.Container) -> bool:
        """Pull the latest image of the container's tag, True if it is newer than the container's image."""
        tagged_reference = self._get_tagged_reference(
            image_reference=container.attrs["Config"]["Image"]
        )
        if tagged_reference is None:
            logger.info("The oxo image is pinned, skipping the update.")
            return False
        repository, tag = tagged_reference
        try:
            latest_image = self._docker_client.images.pull(
                repository=repository, tag=tag
            )
        except docker_errors.DockerException as e:
            logger.warning("Could not pull %s:%s: %s", repository, tag, e)
            return False
        return bool(latest_image.id != container.attrs["Image"])

    def _update_service(self, service_id: str) -> bool:
        """Update a Swarm service to the latest digest of its image tag."""
        try:
            service = cast(
                Callable[..., services.Service], self._docker_client.services.get
            )(service_id=service_id)
            task_template = service.attrs["Spec"]["TaskTemplate"]
            current_image = task_template["ContainerSpec"]["Image"]
            image_name = current_image.split("@", 1)[0]
            _, explicit_tag = docker_utils.parse_repository_tag(repo_name=image_name)
            tagged_reference = self._get_tagged_reference(image_reference=image_name)
            if tagged_reference is None or (
                "@" in current_image and explicit_tag is None
            ):
                logger.info("The oxo service image is pinned, skipping the update.")
                return False
            repository, tag = tagged_reference
            distribution = cast(
                Callable[..., dict[str, Any]],
                self._docker_client.api.inspect_distribution,
            )(image=f"{repository}:{tag}")
            latest_digest = distribution["Descriptor"]["digest"]
            if current_image.endswith(f"@{latest_digest}") is True:
                logger.debug("The oxo service runs the latest image.")
                return False
            task_template["ContainerSpec"]["Image"] = (
                f"{repository}:{tag}@{latest_digest}"
            )
            self._docker_client.api.update_service(
                service=service.id,
                version=service.version,
                task_template=task_template,
                fetch_current_spec=True,
            )
        except docker_errors.DockerException as e:
            logger.warning("Could not update the oxo service: %s", e)
            return False
        logger.info("oxo service updated to %s:%s@%s.", repository, tag, latest_digest)
        return True

    def _start_replacement(self, container: containers.Container) -> bool:
        """Start a helper container on the host that replaces the current oxo container."""
        socket_source = self._get_docker_socket_source(container=container)
        if socket_source is None:
            logger.warning(
                "The Docker socket is not mounted at %s, cannot replace the oxo container.",
                DOCKER_SOCKET_PATH,
            )
            return False
        script = (
            resources.files(REPLACE_CONTAINER_SCRIPT_PACKAGE)
            .joinpath(REPLACE_CONTAINER_SCRIPT)
            .read_text(encoding="utf-8")
        )
        try:
            self._docker_client.containers.run(
                image=str(container.attrs["Image"]),
                entrypoint=[HELPER_PYTHON, "-c", script],
                command=["--container-id", str(container.id)],
                volumes={socket_source: {"bind": DOCKER_SOCKET_PATH, "mode": "rw"}},
                detach=True,
                auto_remove=True,
            )
        except docker_errors.DockerException as e:
            logger.warning("Could not start the oxo container replacement: %s", e)
            return False
        logger.info("Replacing the oxo container with the latest image.")
        time.sleep(CONTAINER_REPLACEMENT_WAIT.total_seconds())
        logger.warning("The oxo container was not replaced.")
        return False

    def _get_docker_socket_source(self, container: containers.Container) -> str | None:
        """Return the host path of the Docker socket mounted in the container, None when it is not mounted."""
        for mount in container.attrs.get("Mounts") or []:
            if mount.get("Destination") == DOCKER_SOCKET_PATH:
                return str(mount["Source"])
        return None
