"""Doctor check of the Docker engine used to run the scan agents."""

import contextlib
import datetime
import re
import shutil
from typing import Any

import docker
from docker import errors

from ostorlab.cli import docker_requirements_checker
from ostorlab.doctor import check
from ostorlab.doctor import network
from ostorlab.runtimes.local import runtime as local_runtime

NAME = "Docker"
UNIVERSE_LABEL = "ostorlab.universe"
# A scan resource created less than this ago may belong to a scan that is still starting.
RECENT = datetime.timedelta(hours=2)
# A task in one of these states belongs to a scan that runs or is starting, e.g. still pulling its images.
_ALIVE_TASK_STATES = {
    "new",
    "allocated",
    "pending",
    "assigned",
    "accepted",
    "preparing",
    "ready",
    "starting",
    "running",
}


def _leftovers(client: docker.DockerClient) -> tuple[list[str], list[str]]:
    """Services and networks that earlier scans left behind. Nothing of a scan that runs now.

    Returns:
        The names of the services of the scans with no running task, and the scan networks with nothing running.
        Both are empty when Docker cannot list them.
    """
    now = datetime.datetime.now(datetime.UTC)
    try:
        services_by_universe: dict[str, list[str]] = {}
        alive_universes = set()
        # Networks that a service with a live task uses, whatever its labels: by ID or by name.
        used_networks = set()
        for service in client.services.list():
            spec = service.attrs.get("Spec") or {}
            labels = spec.get("Labels") or {}
            alive = _is_alive(service, now)
            if alive is True:
                for attachment in (spec.get("TaskTemplate") or {}).get(
                    "Networks"
                ) or []:
                    used_networks.add(str(attachment.get("Target")))
            if UNIVERSE_LABEL not in labels:
                continue
            universe = str(labels.get(UNIVERSE_LABEL))
            services_by_universe.setdefault(universe, []).append(str(service.name))
            if alive is True:
                alive_universes.add(universe)
        # greedy: with the containers attached to each network.
        networks = client.networks.list(
            names=[local_runtime.NETWORK_PREFIX], greedy=True
        )
    except errors.DockerException:
        return [], []
    dead_services = [
        name
        for universe, names in services_by_universe.items()
        if universe not in alive_universes
        for name in names
    ]
    prefix = f"{local_runtime.NETWORK_PREFIX}_"
    orphan_networks = [
        str(network.name)
        for network in networks
        if str(network.name).startswith(prefix) is True
        and str(network.name)[len(prefix) :] not in alive_universes
        and str(network.id) not in used_networks
        and str(network.name) not in used_networks
        and len(network.attrs.get("Containers") or {}) == 0
        and _is_recent(network.attrs.get("Created"), now) is False
    ]
    return dead_services, orphan_networks


def _is_alive(service: Any, now: datetime.datetime) -> bool:
    """Whether a service may belong to a running scan. True when its tasks cannot be read, e.g. it was just
    removed: better miss a leftover than report a running scan."""
    if _is_recent(service.attrs.get("CreatedAt"), now) is True:
        return True
    try:
        tasks = service.tasks()
    except errors.DockerException:
        return True
    return any(
        (task.get("Status") or {}).get("State") in _ALIVE_TASK_STATES for task in tasks
    )


def _is_recent(created: Any, now: datetime.datetime) -> bool:
    """Whether Docker created it in the last hours, e.g. a scan still pulling its images. True when unknown."""
    match = re.match(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})?$",
        str(created),
    )
    if match is None:
        return True
    zone = match.group(2) or "Z"
    created_at = datetime.datetime.fromisoformat(
        match.group(1) + ("+00:00" if zone == "Z" else zone)
    )
    return now - created_at < RECENT


def _leftovers_fix(dead_services: list[str], orphan_networks: list[str]) -> str:
    commands = []
    if len(dead_services) > 0:
        commands.append(f"docker service rm {' '.join(dead_services)}")
    if len(orphan_networks) > 0:
        commands.append(f"docker network rm {' '.join(orphan_networks)}")
    return "Remove what earlier scans left behind: " + "; ".join(commands)


def check_docker(context: check.Context) -> check.CheckResult:
    """Check that Docker is reachable, usable by the current user and running in swarm mode."""
    if docker_requirements_checker.is_sys_arch_supported() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="CPU architecture not supported",
            fix="Run the scanner on an x86_64 or arm64 machine.",
        )
    if docker_requirements_checker.is_docker_installed() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="Docker is not running",
            fix="Start the Docker daemon: sudo systemctl start docker",
        )
    if docker_requirements_checker.is_user_permitted() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="the current user is not allowed to use Docker",
            fix="Add the user to the docker group: sudo usermod -aG docker $USER, then log in again.",
        )
    # After the stopped and permission cases, which hold without the CLI too: the oxo image has no Docker CLI
    # and talks to the mounted Docker socket, so only a missing CLI with no reachable daemon means not installed.
    if (
        shutil.which("docker") is None
        and docker_requirements_checker.is_docker_working() is False
    ):
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="Docker is not installed",
            fix="Install Docker and start it: https://docs.docker.com/engine/install/",
        )
    if docker_requirements_checker.is_docker_working() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="Docker does not answer",
            fix="Check the Docker daemon: sudo systemctl status docker.",
        )

    try:
        with contextlib.closing(docker.from_env()) as client:
            info = client.info()
            dead_services, orphan_networks = _leftovers(client)
    except errors.DockerException as e:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="could not read the Docker engine information",
            details=[network.describe(e)],
            fix="Check the Docker daemon: sudo systemctl status docker.",
        )

    version = info.get("ServerVersion", "unknown")
    swarm = info.get("Swarm") or {}
    details: list[str] = []
    node_state = swarm.get("LocalNodeState")
    if node_state == "inactive":
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=f"Docker {version}, swarm mode is not active",
            details=details,
            fix="The scanner turns swarm mode on by itself. If it fails, run: docker swarm init",
        )
    if node_state == "locked":
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"Docker {version}, the swarm is locked",
            details=details,
            fix="Unlock the swarm with its unlock key: docker swarm unlock",
        )
    if node_state != "active":
        swarm_error = swarm.get("Error")
        if isinstance(swarm_error, str) and len(swarm_error) > 0:
            details.append(swarm_error)
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"Docker {version}, swarm is in the {node_state} state",
            details=details,
            fix="Check the swarm with docker info, or leave it and let the scanner create a new one: docker swarm leave --force",
        )
    if swarm.get("ControlAvailable") is not True:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"Docker {version}, this node is not a swarm manager",
            details=details,
            fix="Run the scanner on a swarm manager node, or leave the swarm: docker swarm leave",
        )
    if len(dead_services) > 0 or len(orphan_networks) > 0:
        if len(dead_services) > 0:
            details.append(f"Services of finished scans: {', '.join(dead_services)}")
        if len(orphan_networks) > 0:
            details.append(f"Networks of finished scans: {', '.join(orphan_networks)}")
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=f"Docker {version}, swarm mode active, earlier scans left services or networks behind",
            details=details,
            fix=_leftovers_fix(dead_services, orphan_networks),
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=f"Docker {version}, swarm mode active",
        details=details,
    )
