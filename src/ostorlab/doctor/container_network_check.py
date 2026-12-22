"""Doctor check of the network as the scan agents see it, from inside a container."""

import ipaddress
import socket
import struct
import sys

import docker
from docker import errors

from ostorlab.doctor import check
from ostorlab.doctor import network
from ostorlab.doctor import ostorlab_services_check

NAME = "Container network"
ROUTES_FILE = "/proc/net/route"
# Interfaces created by Docker itself: their routes are Docker's own networks, not the company's.
_DOCKER_INTERFACE_PREFIXES = ("docker", "br-", "veth", "vx", "docker_gwbridge")


def _host_routes() -> list[ipaddress.IPv4Network]:
    """Networks the machine routes to, other than the default route and Docker's own networks. Linux only."""
    if sys.platform != "linux":
        return []
    routes = []
    try:
        with open(ROUTES_FILE, encoding="utf-8") as routes_file:
            lines = routes_file.read().splitlines()[1:]
    except OSError:
        return []
    for line in lines:
        fields = line.split()
        if len(fields) < 8:
            continue
        interface, destination, mask = fields[0], fields[1], fields[7]
        if interface.startswith(_DOCKER_INTERFACE_PREFIXES) is True:
            continue
        address = socket.inet_ntoa(struct.pack("<L", int(destination, 16)))
        netmask = socket.inet_ntoa(struct.pack("<L", int(mask, 16)))
        route = ipaddress.IPv4Network(f"{address}/{netmask}", strict=False)
        if route.prefixlen == 0:
            continue
        routes.append(route)
    return routes


def _docker_subnets() -> dict[str, ipaddress.IPv4Network]:
    """Subnets of the Docker networks, by network name."""
    subnets = {}
    try:
        docker_networks = docker.from_env().networks.list()
    except errors.DockerException:
        return {}
    for docker_network in docker_networks:
        for config in (docker_network.attrs.get("IPAM") or {}).get("Config") or []:
            subnet = config.get("Subnet")
            if subnet is None:
                continue
            try:
                parsed = ipaddress.ip_network(subnet, strict=False)
            except ValueError:
                continue
            if isinstance(parsed, ipaddress.IPv4Network):
                subnets[str(docker_network.name)] = parsed
    return subnets


def _overlaps() -> list[str]:
    """Docker networks that use the same addresses as a network the machine reaches."""
    routes = _host_routes()
    overlaps = []
    for name, subnet in _docker_subnets().items():
        for route in routes:
            if subnet.overlaps(route) is True:
                overlaps.append(f"Docker network {name} ({subnet}) overlaps {route}")
    return overlaps


def check_container_network(context: check.Context) -> check.CheckResult:
    """Reach the Ostorlab endpoints and the targets from the machine and from a container, and compare."""
    urls = {
        **ostorlab_services_check.endpoints(context),
        **{f"Target {target}": target for target in context.targets},
    }
    try:
        from_container = network.probe_from_container(list(urls.values()))
    except network.ContainerProbeError as e:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="could not start a test container",
            details=[str(e)],
            fix=f"Fix Docker first if the Docker check failed, then check that this machine can pull "
            f"{network.PROBE_IMAGE} from Docker Hub.",
        )

    details = []
    blocked_for_containers = []
    unreachable_targets = []
    reachable = 0
    for name, url in urls.items():
        container_result = from_container.get(url)
        if container_result is not None and container_result.reachable is True:
            reachable += 1
            details.append(f"✓ {name}")
            continue
        host_result = network.probe_from_host(url)
        container_error = (
            container_result.error if container_result is not None else "no answer"
        )
        if host_result.reachable is True or host_result.tls_intercepted is True:
            blocked_for_containers.append(network.host_port(url))
            details.append(
                f"✗ {name}: reachable from this machine, not from a container ({container_error})"
            )
        elif url in context.targets:
            unreachable_targets.append(url)
            details.append(
                f"✗ {name}: not reachable from this machine either ({host_result.error})"
            )
        else:
            # Not reachable at all: reported by the Ostorlab services check.
            details.append(
                f"✗ {name}: not reachable from this machine ({host_result.error}) "
                f"nor from a container ({container_error})"
            )

    overlaps = _overlaps()
    details.extend(overlaps)

    if len(blocked_for_containers) > 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"{len(blocked_for_containers)} address(es) reachable from this machine but not from containers",
            details=details,
            fix=(
                f"A firewall rule or the Docker network setup blocks container traffic to "
                f"{', '.join(blocked_for_containers)}. Allow traffic from the Docker networks "
                "(docker network inspect) like the machine's own"
                + (
                    ", and move Docker's address pool off your network (default-address-pools in "
                    "/etc/docker/daemon.json)."
                    if len(overlaps) > 0
                    else "."
                )
            ),
        )
    if len(unreachable_targets) > 0 or len(overlaps) > 0:
        fixes = []
        if len(unreachable_targets) > 0:
            fixes.append(
                f"Open access from this machine to {', '.join(network.host_port(url) for url in unreachable_targets)}."
            )
        if len(overlaps) > 0:
            fixes.append(
                "Move Docker's address pool off your network (default-address-pools in /etc/docker/daemon.json), "
                "otherwise scans cannot reach the hosts in the overlapping range."
            )
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="some addresses may not be reachable by the scans",
            details=details,
            fix=" ".join(fixes),
        )
    summary = f"{reachable} addresses reachable from containers"
    if reachable < len(urls):
        # The others are not reachable at all: the Ostorlab services check reports them.
        summary = f"{reachable} of {len(urls)} addresses reachable from containers"
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=summary,
        details=details,
    )
