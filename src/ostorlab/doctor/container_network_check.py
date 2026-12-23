"""Doctor check of the network as the scan agents see it, from inside a container."""

import ipaddress
import os
import socket
import struct
import sys
import urllib.parse

import docker
from docker import errors

from ostorlab import auto_updater
from ostorlab.doctor import check
from ostorlab.doctor import network
from ostorlab.doctor import ostorlab_services_check

NAME = "Container network"
ROUTES_FILE = "/proc/net/route"
# Interfaces created by Docker itself: their routes are Docker's own networks, not the company's.
_DOCKER_INTERFACE_PREFIXES = ("docker", "br-", "veth", "vx-")
# Proxy variables of this machine. The scan containers do not get them.
_PROXY_VARIABLES = (
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
)


def _read_host_routes() -> list[ipaddress.IPv4Network]:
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
        # Several routes can reach the same network, e.g. two interfaces or metrics: list it once.
        if route.prefixlen == 0 or route in routes:
            continue
        routes.append(route)
    return routes


def _list_docker_subnets() -> dict[str, list[ipaddress.IPv4Network]]:
    """IPv4 subnets of the Docker networks, by network name. A network can have several."""
    subnets: dict[str, list[ipaddress.IPv4Network]] = {}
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
                subnets.setdefault(str(docker_network.name), []).append(parsed)
    return subnets


def _is_in_container() -> bool:
    """Whether the doctor runs in a container, e.g. the oxo image: its routes are the container's, not the machine's."""
    return (
        os.environ.get(auto_updater.OFFICIAL_DOCKER_IMAGE_ENVIRONMENT_VARIABLE)
        == "true"
        or os.path.exists("/.dockerenv") is True
    )


def _find_overlaps() -> list[str]:
    """Docker networks that use the same addresses as a network the machine reaches."""
    routes = _read_host_routes()
    overlaps = []
    for name, subnets in _list_docker_subnets().items():
        for subnet in subnets:
            for route in routes:
                if subnet.overlaps(route) is True:
                    overlaps.append(
                        f"Docker network {name} ({subnet}) overlaps {route}"
                    )
    return overlaps


def _parse_target_url(target: str) -> str | None:
    """The target as a URL, https when no scheme is given. None when it has no host or a malformed one."""
    url = target if "://" in target else f"https://{target}"
    try:
        parsed = urllib.parse.urlparse(url)
        # .port raises ValueError for a port that is not a number or out of range.
        if parsed.scheme not in ("http", "https") or parsed.hostname is None:
            return None
        _ = parsed.port
    except ValueError:
        return None
    return url


def _parse_scheme(target: str) -> str:
    """The scheme written in the target, empty without one."""
    if "://" not in target:
        return ""
    return target.split("://", 1)[0].lower()


def _format_addresses(count: int) -> str:
    return f"{count} address{'' if count == 1 else 'es'}"


def _find_host_proxy() -> str | None:
    """The first proxy variable set on this machine, None without one."""
    return next(
        (name for name in _PROXY_VARIABLES if len(os.environ.get(name, "")) > 0), None
    )


def check_container_network(context: check.Context) -> check.CheckResult:
    """Reach the services the scans need and the targets from the machine and from a container, and compare."""
    details = []
    invalid_targets = []
    skipped_targets = []
    target_urls = []
    for target in context.targets:
        target_url = _parse_target_url(target)
        if target_url is not None:
            target_urls.append(target_url)
        elif _parse_scheme(target) not in ("", "http", "https"):
            skipped_targets.append(target)
            details.append(
                f"! Target {target}: not checked, only http and https targets are checked"
            )
        else:
            invalid_targets.append(target)
            details.append(f"✗ Target {target}: not a URL")
    urls = ostorlab_services_check.container_endpoints(context)
    for url in target_urls:
        # A target that is also an Ostorlab endpoint is probed and reported once.
        if url not in urls.values():
            urls[f"Target {url}"] = url
    probe_error = ""
    with network.create_scan_network() as scan_network:
        on_default_network = scan_network is None
        if on_default_network is True:
            details.append(
                "Tested from Docker's default network, not a scan network: Docker could not create one "
                "(is Swarm active?)."
            )
        try:
            from_container = network.probe_from_container(
                list(urls.values()), network=scan_network
            )
        except network.ContainerProbeError as e:
            from_container = None
            probe_error = str(e)
    if from_container is None:
        fix = (
            f"Fix Docker first if the Docker check failed, then check that this machine can pull "
            f"{network.PROBE_IMAGE} from Docker Hub."
        )
        if len(invalid_targets) > 0:
            fix += f" Pass {', '.join(invalid_targets)} as a URL, e.g. --target https://host.example.com."
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="could not start a test container",
            details=details + [probe_error],
            fix=fix,
        )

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
            # Two endpoints can share a host, e.g. a custom API and scanner API: name it once in the fix.
            if network.host_port(url) not in blocked_for_containers:
                blocked_for_containers.append(network.host_port(url))
            details.append(
                f"✗ {name}: reachable from this machine, not from a container ({container_error})"
            )
        elif url in target_urls:
            if network.host_port(url) not in unreachable_targets:
                unreachable_targets.append(network.host_port(url))
            details.append(
                f"✗ {name}: not reachable from this machine either ({host_result.error})"
            )
        else:
            # Not reachable at all: reported by the Ostorlab services check.
            details.append(
                f"✗ {name}: not reachable from this machine ({host_result.error}) "
                f"nor from a container ({container_error})"
            )

    overlaps_skipped = None
    if _is_in_container() is True:
        overlaps_skipped = (
            "the doctor runs in a container and sees only the container's routes"
        )
    elif sys.platform != "linux":
        overlaps_skipped = "Linux only"
    if overlaps_skipped is not None:
        overlaps = []
        details.append(
            f"Overlaps with the machine's networks not checked: {overlaps_skipped}."
        )
    else:
        overlaps = _find_overlaps()
        details.extend(overlaps)

    fixes = []
    if len(blocked_for_containers) > 0:
        fixes.append(
            f"A firewall rule or the Docker network setup blocks container traffic to "
            f"{', '.join(blocked_for_containers)}. Allow traffic from the Docker networks "
            "(docker network inspect) like the machine's own."
        )
        proxy = _find_host_proxy()
        if proxy is not None:
            fixes.append(
                f"{proxy} is set on this machine, the scan containers do not use it: if this machine reaches "
                "them through that proxy, the containers need direct access."
            )
    if len(unreachable_targets) > 0:
        fixes.append(
            f"Open access from this machine to {', '.join(unreachable_targets)}."
        )
    if len(invalid_targets) > 0:
        fixes.append(
            f"Pass {', '.join(invalid_targets)} as a URL, e.g. --target https://host.example.com."
        )
    if len(overlaps) > 0:
        fixes.append(
            "Move Docker's address pool off your network (default-address-pools in /etc/docker/daemon.json), "
            "otherwise scans cannot reach the hosts in the overlapping range."
        )

    if len(blocked_for_containers) > 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"{_format_addresses(len(blocked_for_containers))} reachable from this machine but not from containers",
            details=details,
            fix=" ".join(fixes),
        )
    if len(fixes) > 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.WARNING,
            summary="some addresses may not be reachable by the scans",
            details=details,
            fix=" ".join(fixes),
        )
    summary = f"{_format_addresses(reachable)} reachable from containers"
    if reachable < len(urls):
        # The others are not reachable at all: the Ostorlab services check reports them.
        summary = (
            f"{reachable} of {_format_addresses(len(urls))} reachable from containers"
        )
    if len(skipped_targets) > 0:
        # The details of an OK result are not shown: say it in the summary.
        summary += f", {', '.join(skipped_targets)} not checked (only http and https targets are)"
    if on_default_network is True:
        # The details of an OK result are not shown: say it in the summary.
        summary += ", tested from Docker's default network, not a scan network"
    if overlaps_skipped is not None:
        # The details of an OK result are not shown: say it in the summary.
        summary += ", Docker network overlaps not checked"
    return check.CheckResult(
        name=NAME,
        status=check.Status.OK,
        summary=summary,
        details=details,
    )
