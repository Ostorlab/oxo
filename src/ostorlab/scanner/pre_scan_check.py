"""Checks of what a scan needs, run by the scanner right before starting it.

Unlike `ostorlab doctor`, which checks the machine, these checks look at one scan: its agents, its targets and
what an earlier attempt at the same scan may have left behind. They only report: each problem is written with its fix
to the scanner's local log, nothing is sent to the platform, and the scan always starts.
"""

import logging
from collections.abc import Callable
from typing import Any

import docker
from docker import errors

from ostorlab.assets import api_schema as api_schema_asset
from ostorlab.assets import domain_name as domain_name_asset
from ostorlab.assets import link as link_asset
from ostorlab.cli import agent_fetcher
from ostorlab.doctor import check
from ostorlab.doctor import container_network_check
from ostorlab.doctor import disk_check
from ostorlab.runtimes.local import runtime as local_runtime
from ostorlab.scanner import callbacks

logger = logging.getLogger(__name__)

# Testing every target of a large scan would delay its start: the first ones show a network problem as well.
MAX_TARGETS = 5


def _scan_targets(request: dict[str, Any]) -> list[str]:
    """URLs of the web targets of the scan."""
    urls = []
    for asset in callbacks._extract_assets(asset_data=request.get("asset")):
        if isinstance(asset, link_asset.Link):
            urls.append(asset.url)
        elif isinstance(asset, api_schema_asset.ApiSchema):
            urls.append(asset.endpoint_url)
        elif isinstance(asset, domain_name_asset.DomainName):
            urls.append(f"https://{asset.name}/")
    return list(dict.fromkeys(urls))[:MAX_TARGETS]


def check_agents(
    request: dict[str, Any], api_key: str | None, api_url: str | None
) -> check.CheckResult:
    """Check that every agent of the scan can be found on the store with this API key."""
    definition = callbacks._extract_agent_group_definition(
        request=request.get("agentGroup") or {}
    )
    missing = []
    for agent in definition.agents:
        try:
            agent_fetcher.get_details(
                agent.key,
                use_experimental=request.get("useExperimentalAgents", False) is True,
                api_key=api_key,
                channel=callbacks._extract_channel(request=request),
                api_url=api_url,
            )
        except agent_fetcher.AgentDetailsNotFound:
            missing.append(agent.key)
    if len(missing) > 0:
        return check.CheckResult(
            name="Scan agents",
            status=check.Status.ERROR,
            summary=f"{len(missing)} of {len(definition.agents)} agents not found",
            details=[f"✗ {key}" for key in missing],
            fix="The organization of the API key may not have access to these agents: contact support.",
        )
    return check.CheckResult(
        name="Scan agents",
        status=check.Status.OK,
        summary=f"{len(definition.agents)} agents found",
    )


def check_leftovers(scan_id: int) -> check.CheckResult:
    """Check that an earlier attempt at the same scan did not leave services or a network behind."""
    label = f"ostorlab.universe={scan_id}"
    network_name = f"{local_runtime.NETWORK_PREFIX}_{scan_id}"
    try:
        client = docker.from_env()
        services = client.services.list(filters={"label": label})
        networks = client.networks.list(names=[network_name])
    except errors.DockerException as e:
        return check.CheckResult(
            name="Scan leftovers",
            status=check.Status.WARNING,
            summary="could not list the Docker services",
            details=[str(e)],
        )
    if len(services) == 0 and len(networks) == 0:
        return check.CheckResult(
            name="Scan leftovers", status=check.Status.OK, summary="none"
        )
    return check.CheckResult(
        name="Scan leftovers",
        status=check.Status.WARNING,
        summary=f"{len(services)} service(s) and {len(networks)} network(s) left by an earlier attempt",
        fix=(
            f"Remove only this scan's leftovers: docker service rm $(docker service ls -q --filter label={label}); "
            f"docker network rm {network_name}"
        ),
    )


def _log_problem(scan_id: Any, result: check.CheckResult) -> None:
    """Write one line per problem to the local log: what is wrong, on what, and how to fix it."""
    if result.status == check.Status.OK:
        return
    line = f"Scan {scan_id}: {result.name}: {result.summary}"
    failed = [
        detail.removeprefix("✗").strip()
        for detail in result.details
        if detail.startswith("✓") is False
    ]
    if len(failed) > 0:
        line = f"{line} ({'; '.join(failed)})"
    if result.fix is not None:
        line = f"{line}. Fix: {result.fix}"
    else:
        line = f"{line}."
    logger.warning(line)


def run(
    request: dict[str, Any], api_key: str | None, api_url: str | None
) -> list[check.CheckResult]:
    """Run the checks of a scan and log each problem as soon as it is found. Never raises: a check that fails is
    reported as a warning."""
    scan_id = request.get("id")
    results = []
    # Leftovers first: it is quick and must look before the scan creates its own services. A check that does not
    # apply, e.g. the disk check when Docker does not answer, gives None.
    checks: list[Callable[[], check.CheckResult | None]] = [
        lambda: check_leftovers(int(str(scan_id))),
        lambda: check_agents(request, api_key, api_url),
        lambda: disk_check.check_disk(check.Context()),
        lambda: container_network_check.check_container_network(
            check.Context(api_url=api_url, targets=tuple(_scan_targets(request)))
        ),
    ]
    for run_check in checks:
        try:
            result = run_check()
        except Exception as e:
            logger.exception("A pre-scan check of scan %s could not run.", scan_id)
            result = check.CheckResult(
                name="Pre-scan check",
                status=check.Status.WARNING,
                summary="could not run",
                details=[type(e).__name__],
            )
        if result is None:
            continue
        results.append(result)
        _log_problem(scan_id, result)
    return results
