"""Doctor check of the Docker engine used to run the scan agents."""

import docker
from docker import errors

from ostorlab.cli import docker_requirements_checker
from ostorlab.doctor import check

NAME = "Docker"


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
            fix="Install Docker and start it: https://docs.docker.com/engine/install/",
        )
    if docker_requirements_checker.is_user_permitted() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="the current user is not allowed to use Docker",
            fix="Add the user to the docker group: sudo usermod -aG docker $USER, then log in again.",
        )
    if docker_requirements_checker.is_docker_working() is False:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="Docker does not answer",
            fix="Check the Docker daemon: sudo systemctl status docker.",
        )

    try:
        info = docker.from_env().info()
    except errors.DockerException as e:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary="could not read the Docker engine information",
            details=[str(e)],
            fix="Check the Docker daemon: sudo systemctl status docker.",
        )

    version = info.get("ServerVersion", "unknown")
    swarm = info.get("Swarm") or {}
    details = [f"Docker {version}"]
    if swarm.get("LocalNodeState") != "active":
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=f"Docker {version}, swarm mode is not active",
            details=details,
            fix="The scanner turns swarm mode on by itself. If it fails, run: docker swarm init",
        )
    if swarm.get("ControlAvailable") is not True:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"Docker {version}, this node is not a swarm manager",
            details=details,
            fix="Run the scanner on a swarm manager node, or leave the swarm: docker swarm leave",
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=f"Docker {version}, swarm mode active",
        details=details,
    )
