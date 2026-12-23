"""Doctor check of the services the scanner and its agents reach.

The platform gives the list, so it follows what the agents really use. A blocked Ostorlab service stops scans and
is an error; a blocked third-party service only weakens some agents and is a warning. Without the platform list
(no scanner, or an older platform), a built-in list of the services every scan needs is used.
"""

import dataclasses
import enum
import logging
import os
import urllib.parse
from concurrent import futures

import httpx

from ostorlab import configuration_manager
from ostorlab.apis import scanner_doctor_hosts
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner as api_runner
from ostorlab.apis.runners import scanner_runner
from ostorlab.doctor import account_check
from ostorlab.doctor import check
from ostorlab.doctor import network

logger = logging.getLogger(__name__)

NAME = "Ostorlab services"
IP_NOT_ALLOWED_ERROR = "this machine's public IP is not allowed"
IP_ALLOWLIST_FIX = "Ask Ostorlab support to allow this machine's public IP."
DOCKER_HUB_REGISTRY_URL = "https://registry-1.docker.io/v2/"
DOCKER_HUB_AUTH_URL = "https://auth.docker.io/token"
# Docker Hub redirects image downloads to its CDN: a firewall that only allows the registry still fails the pulls.
DOCKER_HUB_DOWNLOADS_URL = "https://production.cloudflare.docker.com/"
# Probing many hosts one by one behind a firewall that drops traffic would take minutes.
MAX_PARALLEL_PROBES = 16


class Owner(enum.Enum):
    OSTORLAB = "OSTORLAB"
    THIRD_PARTY = "THIRD_PARTY"


@dataclasses.dataclass(frozen=True)
class Service:
    """A service to reach: an HTTP(S) URL, or a host and port for other protocols.

    A service behind an IP allowlist answers 403 to a machine whose public IP is not on it.
    """

    name: str
    owner: Owner
    url: str | None = None
    host: str | None = None
    port: int | None = None
    ip_allowlist: bool = False

    @property
    def address(self) -> str:
        if self.url is not None:
            return network.host_port(self.url)
        return f"{self.host}:{self.port}"


def _format_service_count(count: int, kind: str = "") -> str:
    return f"{count} {kind}service{'' if count == 1 else 's'}"


def endpoints(context: check.Context) -> dict[str, str]:
    """The Ostorlab endpoints every scan needs, by name. Also tested from a container by the container network
    check."""
    return {
        "Ostorlab API": context.api_url
        or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        "Ostorlab scanner API": context.scanner_url
        or scanner_runner.SCANNER_GRAPHQL_ENDPOINT,
        "Docker Hub registry": DOCKER_HUB_REGISTRY_URL,
        "Docker Hub authentication": DOCKER_HUB_AUTH_URL,
        "Docker Hub downloads": DOCKER_HUB_DOWNLOADS_URL,
    }


def _list_built_in_services(context: check.Context) -> list[Service]:
    return [
        Service(name=name, owner=Owner.OSTORLAB, url=url)
        for name, url in endpoints(context).items()
    ]


def _fetch_platform_services(context: check.Context) -> list[Service] | None:
    """The services listed by the platform for this scanner, None when it gives none."""
    if context.scanner_id is None:
        return None
    try:
        # A corrupt token file raises here: fall back to the built-in list.
        if (
            context.api_key is None
            and configuration_manager.ConfigurationManager().authorization_token is None
        ):
            return None
        # The API down: the built-in list, without waiting for the runner's long timeout.
        if (
            account_check.find_unreachable_api(
                context.api_url or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT
            )
            is not None
        ):
            return None
        runner = authenticated_runner.AuthenticatedAPIRunner(
            api_key=context.api_key,
            endpoint=context.api_url,
        )
        try:
            response = runner.execute(
                scanner_doctor_hosts.ScannerDoctorHostsAPIRequest(
                    scanner_id=context.scanner_id
                )
            )
        except api_runner.UnauthorizedError:
            raise
        except api_runner.ResponseError:
            # A platform that does not know ipAllowlist yet answers an error: ask again without it.
            response = runner.execute(
                scanner_doctor_hosts.ScannerDoctorHostsAPIRequest(
                    scanner_id=context.scanner_id, with_ip_allowlist=False
                )
            )
    # ValueError: a body that is not JSON. AttributeError: JSON that is not an object, e.g. [].
    except (
        api_runner.Error,
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        AttributeError,
    ) as e:
        logger.debug("Could not get the hosts to check from the platform: %s", e)
        return None
    try:
        scanners = ((response.get("data") or {}).get("scanners") or {}).get(
            "scanners"
        ) or []
        hosts = (
            (scanners[0].get("config") or {}).get("doctorHosts") or []
            if len(scanners) > 0
            else []
        )
        hosts = list(hosts)
    except (AttributeError, KeyError, TypeError, IndexError):
        # A proxy can answer 200 with JSON that is not a GraphQL answer.
        logger.debug("The platform answered the hosts query in an unknown shape.")
        return None
    if len(hosts) == 0:
        return None
    services = []
    for host in hosts:
        try:
            owner = Owner(host["owner"])
            scheme = str(host["scheme"]).lower()
            port = int(host["port"])
            if scheme not in ("http", "https", "tcp") or (1 <= port <= 65535) is False:
                raise ValueError(f"unsupported host {scheme}:{port}")
            name = str(host.get("purpose") or host["host"])
            ip_allowlist = host.get("ipAllowlist") is True
            if scheme == "tcp":
                services.append(
                    Service(
                        name=name,
                        owner=owner,
                        host=str(host["host"]),
                        port=port,
                        ip_allowlist=ip_allowlist,
                    )
                )
            else:
                services.append(
                    Service(
                        name=name,
                        owner=owner,
                        url=f"{scheme}://{host['host']}:{port}/",
                        ip_allowlist=ip_allowlist,
                    )
                )
        except (KeyError, TypeError, ValueError):
            logger.debug("Skipping a host the platform gave in an unknown shape.")
    # The platform can list a host twice, e.g. for two purposes: probe and show it once.
    unique: dict[str, Service] = {}
    for service in services:
        unique.setdefault(service.address, service)
    services = list(unique.values())
    if len(services) == 0:
        return None
    # The endpoints this scanner is configured with may differ from the platform defaults.
    configured = {service.address for service in services}
    missing = [
        service
        for service in _list_built_in_services(context)
        if service.address not in configured
    ]
    return missing + services


def list_container_endpoints(context: check.Context) -> dict[str, str]:
    """The services the scan agents reach, by name: the platform's list for this scanner, else the built-in endpoints.

    Tested from a container by the container network check. A TCP service is given as tcp://host:port.
    """
    services = _fetch_platform_services(context) or _list_built_in_services(context)
    urls: dict[str, str] = {}
    for service in services:
        third_party = " (third party)" if service.owner == Owner.THIRD_PARTY else ""
        name = f"{service.name}{third_party}"
        # Two hosts can share a purpose: keep both, named by their address.
        if name in urls:
            name = f"{name} ({service.address})"
        urls[name] = (
            service.url if service.url is not None else f"tcp://{service.address}"
        )
    return urls


def _probe(service: Service) -> network.ProbeResult:
    if service.url is not None:
        result = network.probe_from_host(service.url)
        # Only for a service behind an IP allowlist: other services, e.g. Docker's CDN, answer 403 normally.
        if service.ip_allowlist is True and result.status_code == 403:
            return network.ProbeResult(
                url=service.url,
                reachable=False,
                error=IP_NOT_ALLOWED_ERROR,
                status_code=result.status_code,
            )
        return result
    return network.probe_tcp(str(service.host), int(service.port or 0))


def _find_proxy_address() -> str | None:
    """The host:port of the HTTPS proxy set on this machine, without its credentials. None without one."""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy is None or len(proxy.strip()) == 0:
        return None
    proxy = proxy.strip()
    try:
        parsed = urllib.parse.urlsplit(proxy if "://" in proxy else f"//{proxy}")
        port = parsed.port
    except ValueError:
        return "set in HTTPS_PROXY"
    if parsed.hostname is None:
        return "set in HTTPS_PROXY"
    return parsed.hostname if port is None else f"{parsed.hostname}:{port}"


def check_ostorlab_services(context: check.Context) -> check.CheckResult:
    """Check that every service answers from this machine, and that HTTPS is not intercepted."""
    services = _fetch_platform_services(context) or _list_built_in_services(context)
    # In parallel: behind a firewall that drops traffic, every probe waits for its timeout.
    with futures.ThreadPoolExecutor(
        max_workers=min(len(services), MAX_PARALLEL_PROBES)
    ) as executor:
        probes = list(executor.map(_probe, services))

    details = []
    blocked: dict[Owner, list[str]] = {Owner.OSTORLAB: [], Owner.THIRD_PARTY: []}
    intercepted = []
    ip_not_allowed = []
    reasons = {result.error for result in probes if result.reachable is False}
    # Several services failing for one reason, e.g. a proxy inspecting HTTPS: say it once, in the summary.
    shared_reason = (
        reasons.pop()
        if len(reasons) == 1 and sum(1 for p in probes if p.reachable is False) > 1
        else None
    )
    for service, result in zip(services, probes):
        third_party = " (third party)" if service.owner == Owner.THIRD_PARTY else ""
        if result.reachable is True:
            details.append(f"✓ {service.name}{third_party} ({service.address})")
            continue
        reason = "" if shared_reason is not None else f": {result.error}"
        details.append(f"✗ {service.name}{third_party} ({service.address}){reason}")
        # A custom API and scanner API can share a host: name it once in the fix.
        if result.tls_intercepted is True and service.address not in intercepted:
            intercepted.append(service.address)
        if result.error == IP_NOT_ALLOWED_ERROR:
            ip_not_allowed.append(service.address)
        blocked[service.owner].append(service.address)

    ostorlab_blocked = blocked[Owner.OSTORLAB]
    third_party_blocked = blocked[Owner.THIRD_PARTY]
    if len(ostorlab_blocked) == 0 and len(third_party_blocked) == 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.OK,
            summary=f"{_format_service_count(len(services))} reachable",
            details=details,
        )
    fixes = []
    not_intercepted = [
        address
        for address in dict.fromkeys(ostorlab_blocked + third_party_blocked)
        if address not in intercepted and address not in ip_not_allowed
    ]
    if len(not_intercepted) > 0:
        proxy = _find_proxy_address()
        if proxy is None:
            proxy_fix = (
                "Behind a proxy, set HTTPS_PROXY for the scanner and configure the same proxy for the Docker "
                "daemon."
            )
        else:
            proxy_fix = (
                f"The scanner uses the proxy {proxy}: allow these addresses on that proxy, and configure the "
                "same proxy for the Docker daemon."
            )
        fixes.append(
            f"Allow outbound traffic to {', '.join(not_intercepted)}. {proxy_fix}"
        )
    if len(intercepted) > 0:
        fixes.append(
            f"Exclude {', '.join(intercepted)} from HTTPS inspection: the scanner does not trust the proxy's "
            "certificate."
        )
    if len(ip_not_allowed) > 0:
        fixes.append(IP_ALLOWLIST_FIX)
    shared = "" if shared_reason is None else f": {shared_reason}"
    blocked_summary = _format_service_count(len(ostorlab_blocked), "Ostorlab ")
    if len(third_party_blocked) > 0:
        blocked_summary += (
            f" and {_format_service_count(len(third_party_blocked), 'third-party ')}"
        )
    if len(ostorlab_blocked) > 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.ERROR,
            summary=f"{blocked_summary} not reachable{shared}",
            details=details,
            fix=" ".join(fixes),
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.WARNING,
        summary=f"{_format_service_count(len(third_party_blocked), 'third-party ')} not reachable, some agents will find "
        f"less{shared}",
        details=details,
        fix=" ".join(fixes),
    )
