"""Doctor check of the free disk space where Docker stores the agent images."""

import contextlib
import shutil
from typing import Any

import docker
from docker import errors

from ostorlab.doctor import check

NAME = "Disk"
GIB = 1024**3
# Below this, agent images cannot be downloaded and scans cannot start.
MIN_FREE_GIB = 30
# Below this, the images of a large scan may not fit next to the ones already downloaded.
RECOMMENDED_FREE_GIB = 100
# Space a scanner should have where Docker stores its images.
SCANNER_DISK_GIB = 250


def _fix(root_dir: str, free_gib: int, needed_gib: int) -> str:
    return (
        f"Free {needed_gib - free_gib} GB on the disk holding {root_dir}, or grow it. "
        f"A scanner should have {SCANNER_DISK_GIB} GB for Docker images."
    )


def _docker_info() -> dict[str, Any] | None:
    """The Docker engine information, None when Docker does not answer."""
    try:
        with contextlib.closing(docker.from_env()) as client:
            info: dict[str, Any] = client.info()
    except errors.DockerException:
        return None
    return info


def check_disk(context: check.Context) -> check.CheckResult | None:
    """Check that the disk storing the Docker images has room for the agents of a scan.

    Left out when Docker does not answer: the Docker check already reports it.
    """
    info = _docker_info()
    if info is None:
        return None
    root_dir = info.get("DockerRootDir")
    if isinstance(root_dir, str) is False or len(str(root_dir)) == 0:
        # Docker answers but does not say where it stores its images: say so rather than leave the check out.
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="Docker does not say where it stores its images",
            fix=f"Check that the Docker data disk has at least {RECOMMENDED_FREE_GIB} GB free: "
            "docker info shows the Docker Root Dir, then df -h on it, or the disk image size in Docker "
            "Desktop settings.",
        )
    root_dir = str(root_dir)
    try:
        usage = shutil.disk_usage(root_dir)
    except OSError:
        # Docker Desktop keeps its data inside a virtual machine, out of reach from the host.
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=f"could not read the free space of {root_dir}",
            fix=f"Check that the disk holding {root_dir} has at least {RECOMMENDED_FREE_GIB} GB free: "
            f"df -h {root_dir} on the Docker host, or the disk image size in Docker Desktop settings.",
        )

    free_gib = usage.free // GIB
    total_gib = usage.total // GIB
    summary = f"{free_gib} GB free of {total_gib} GB in {root_dir}"
    if free_gib < MIN_FREE_GIB:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=summary,
            details=[
                f"Scans need at least {MIN_FREE_GIB} GB free to download the agents."
            ],
            fix=_fix(root_dir, free_gib, MIN_FREE_GIB),
        )
    if free_gib < RECOMMENDED_FREE_GIB:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=summary,
            details=[f"Large scans may need up to {RECOMMENDED_FREE_GIB} GB free."],
            fix=_fix(root_dir, free_gib, RECOMMENDED_FREE_GIB),
        )
    return check.CheckResult(name=NAME, status=check.Status.OK, summary=summary)
