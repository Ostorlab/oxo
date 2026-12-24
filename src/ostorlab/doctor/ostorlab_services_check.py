"""Doctor check of the services the scanner and its agents reach.

The list is built into oxo. A blocked Ostorlab service stops scans and is an error; a blocked third-party service only
weakens some agents and is a warning.
"""

import dataclasses
import enum
import os
import urllib.parse
from concurrent import futures

from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import scanner_runner
from ostorlab.doctor import check
from ostorlab.doctor import network

NAME = "Ostorlab services"
DOCKER_HUB_REGISTRY_URL = "https://registry-1.docker.io/v2/"
DOCKER_HUB_AUTH_URL = "https://auth.docker.io/token"
# Docker Hub redirects image downloads to its CDN: a firewall that only allows the registry still fails the pulls.
DOCKER_HUB_DOWNLOADS_URL = "https://production.cloudflare.docker.com/"
# Probing many hosts one by one behind a firewall that drops traffic would take minutes.
MAX_PARALLEL_PROBES = 16

# Services every scan needs, besides the endpoints below, by name.
_OSTORLAB_SERVICES = {
    "Scan files storage (Google Cloud Storage)": "https://storage.googleapis.com/",
    "Scanner logs (Google Cloud Logging)": "https://logging.googleapis.com/",
    "Google Cloud authentication": "https://oauth2.googleapis.com/",
}

# Services some agents use: without them, those agents find less.
_THIRD_PARTY_SERVICES = {
    "oxo updates (PyPI)": "https://pypi.org/",
    "oxo updates downloads (PyPI)": "https://files.pythonhosted.org/",
    "Agent tools and exploits (GitHub)": "https://github.com/",
    "Agent tools and exploits files (GitHub)": "https://raw.githubusercontent.com/",
    "Vulnerable dependencies lookup (OSV)": "https://api.osv.dev/",
    "CVE lookup (NVD)": "https://services.nvd.nist.gov/",
    "Source code rules (Semgrep)": "https://semgrep.dev/",
    "JavaScript packages (npm)": "https://registry.npmjs.org/",
    "Out-of-band vulnerability checks (OAST)": "https://oast.pro/",
}


class Owner(enum.Enum):
    OSTORLAB = "OSTORLAB"
    THIRD_PARTY = "THIRD_PARTY"


@dataclasses.dataclass(frozen=True)
class Service:
    """A service to reach over HTTP(S)."""

    name: str
    owner: Owner
    url: str

    @property
    def address(self) -> str:
        return network.host_port(self.url)


def _format_service_count(count: int, kind: str = "") -> str:
    return f"{count} {kind}service{'' if count == 1 else 's'}"


def endpoints(context: check.Context) -> dict[str, str]:
    """The Ostorlab endpoints every scan needs, by name, with the URLs this scanner is configured with."""
    return {
        "Ostorlab API": context.api_url
        or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        "Ostorlab scanner API": context.scanner_url
        or scanner_runner.SCANNER_GRAPHQL_ENDPOINT,
        "Docker Hub registry": DOCKER_HUB_REGISTRY_URL,
        "Docker Hub authentication": DOCKER_HUB_AUTH_URL,
        "Docker Hub downloads": DOCKER_HUB_DOWNLOADS_URL,
    }


def list_services(context: check.Context) -> list[Service]:
    """List the services to check, the Ostorlab ones first."""
    ostorlab = {**endpoints(context), **_OSTORLAB_SERVICES}
    return [
        Service(name=name, owner=Owner.OSTORLAB, url=url)
        for name, url in ostorlab.items()
    ] + [
        Service(name=name, owner=Owner.THIRD_PARTY, url=url)
        for name, url in _THIRD_PARTY_SERVICES.items()
    ]


def list_container_endpoints(context: check.Context) -> dict[str, str]:
    """List the services the scan agents reach, by name. Tested from a container by the container network check."""
    return {
        f"{service.name}{' (third party)' if service.owner == Owner.THIRD_PARTY else ''}": service.url
        for service in list_services(context)
    }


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
    services = list_services(context)
    # In parallel: behind a firewall that drops traffic, every probe waits for its timeout.
    with futures.ThreadPoolExecutor(
        max_workers=min(len(services), MAX_PARALLEL_PROBES)
    ) as executor:
        probes = list(
            executor.map(lambda service: network.probe_from_host(service.url), services)
        )

    details = []
    blocked: dict[Owner, list[str]] = {Owner.OSTORLAB: [], Owner.THIRD_PARTY: []}
    intercepted = []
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
        for address in dict.fromkeys(ostorlab_blocked)
        if address not in intercepted
    ]
    # The agents reach the third-party services from the scan containers, which do not get the scanner's proxy.
    third_party_not_intercepted = [
        address
        for address in dict.fromkeys(third_party_blocked)
        if address not in intercepted and address not in not_intercepted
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
    if len(third_party_not_intercepted) > 0:
        fixes.append(
            f"Allow outbound traffic to {', '.join(third_party_not_intercepted)} from the scan containers, "
            "meaning from the Docker networks."
        )
    if len(intercepted) > 0:
        fixes.append(
            f"Exclude {', '.join(intercepted)} from HTTPS inspection: the scanner does not trust the proxy's "
            "certificate."
        )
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
