"""Doctor check of the free disk space where Docker stores the agent images."""

import contextlib
import shutil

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


def _docker_root_dir() -> str | None:
    """The directory where Docker stores its images, None when Docker does not answer."""
    try:
        with contextlib.closing(docker.from_env()) as client:
            root_dir: str | None = client.info().get("DockerRootDir")
    except errors.DockerException:
        return None
    if root_dir is None or len(root_dir) == 0:
        return None
    return root_dir


def check_disk(context: check.Context) -> check.CheckResult:
    """Check that the disk storing the Docker images has room for the agents of a scan."""
    root_dir = _docker_root_dir()
    if root_dir is None:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="could not find where Docker stores its images",
            fix="Make Docker reachable first, see the Docker check.",
        )
    try:
        usage = shutil.disk_usage(root_dir)
    except OSError:
        # Docker Desktop keeps its data inside a virtual machine, out of reach from the host.
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary=f"could not read the free space of {root_dir}",
            fix="Check that the Docker disk has at least "
            f"{RECOMMENDED_FREE_GIB} GB free (docker system df).",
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
