"""Doctor check of the Ostorlab and Docker Hub endpoints the scanner needs."""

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


def endpoints(context: check.Context) -> dict[str, str]:
    """The endpoints the scanner and its agents reach, by name."""
    return {
        "Ostorlab API": context.api_url
        or authenticated_runner.AUTHENTICATED_GRAPHQL_ENDPOINT,
        "Ostorlab scanner API": context.scanner_url
        or scanner_runner.SCANNER_GRAPHQL_ENDPOINT,
        "Docker Hub registry": DOCKER_HUB_REGISTRY_URL,
        "Docker Hub authentication": DOCKER_HUB_AUTH_URL,
        "Docker Hub downloads": DOCKER_HUB_DOWNLOADS_URL,
    }


def check_ostorlab_services(context: check.Context) -> check.CheckResult:
    """Check that every endpoint answers from this machine, and that HTTPS is not intercepted."""
    details = []
    blocked: list[str] = []
    intercepted: list[str] = []
    urls = endpoints(context)
    # In parallel: behind a firewall that drops traffic, every probe waits for its timeout.
    with futures.ThreadPoolExecutor(max_workers=len(urls)) as executor:
        probes = list(executor.map(network.probe_from_host, urls.values()))
    for (name, url), result in zip(urls.items(), probes):
        if result.reachable is True:
            details.append(f"✓ {name} ({network.host_port(url)})")
            continue
        details.append(f"✗ {name} ({network.host_port(url)}): {result.error}")
        # A custom API and scanner API can share a host: name it once in the fix.
        addresses = intercepted if result.tls_intercepted is True else blocked
        if network.host_port(url) not in addresses:
            addresses.append(network.host_port(url))

    if len(blocked) == 0 and len(intercepted) == 0:
        return check.CheckResult(
            name=NAME,
            status=check.Status.OK,
            summary=f"{len(details)} endpoints reachable",
            details=details,
        )
    fixes = []
    if len(blocked) > 0:
        fixes.append(
            f"Allow outbound HTTPS to {', '.join(blocked)}. Behind a proxy, set HTTPS_PROXY for the scanner "
            "and configure the same proxy for the Docker daemon."
        )
    if len(intercepted) > 0:
        fixes.append(
            f"Exclude {', '.join(intercepted)} from HTTPS inspection: the scanner does not trust the proxy's "
            "certificate."
        )
    return check.CheckResult(
        name=NAME,
        status=check.Status.ERROR,
        summary=f"{sum(1 for result in probes if result.reachable is False)} of {len(details)} endpoints not reachable",
        details=details,
        fix=" ".join(fixes),
    )
