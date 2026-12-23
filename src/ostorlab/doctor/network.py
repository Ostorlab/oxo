"""Reach a URL from this machine or from inside a container, to tell apart network problems."""

import contextlib
import dataclasses
import json
import os
import re
import socket
import ssl
import urllib.parse
import uuid
from collections.abc import Iterator

import docker
import httpx
from docker import errors
from requests import exceptions as requests_exceptions

from ostorlab import auto_updater
from ostorlab import exceptions

PROBE_TIMEOUT_SECONDS = 10
# Added to the time the probe script can take at worst, for the container to start and stop.
CONTAINER_MARGIN_SECONDS = 30
# Small public image with curl, used to test the network as the scan agents see it.
PROBE_IMAGE = "curlimages/curl:8.11.1"
# Exit codes of curl, see https://curl.se/libcurl/c/libcurl-errors.html
_CURL_ERRORS = {
    6: "the name does not resolve",
    7: "the connection is refused",
    28: "the connection times out",
    35: "the TLS handshake fails",
    60: "the certificate is not trusted",
}
_PROBE_SCRIPT = (
    'for url in "$@"; do '
    'case "$url" in '
    # A TCP service: nc tells whether the port answers, curl's telnet gives the reason when it does not.
    'tcp://*) address="${{url#tcp://}}"; '
    'if nc -z -w {timeout} "${{address%:*}}" "${{address##*:}}" 2>/dev/null; then code=0; else '
    'curl -s -o /dev/null --connect-timeout {timeout} --max-time {timeout} "telnet://$address" </dev/null; '
    "code=$?; [ $code -eq 0 ] && code=7; fi ;; "
    '*) curl -k -s -o /dev/null --connect-timeout {timeout} --max-time {max_time} "$url"; code=$? ;; '
    "esac; "
    'echo "$code $url"; '
    "done"
)


@dataclasses.dataclass(frozen=True)
class ProbeResult:
    """Outcome of reaching a URL.

    Attributes:
        url: The URL.
        reachable: Whether the server answered, whatever the HTTP status.
        error: Why it could not be reached, None when it was.
        tls_intercepted: Whether a certificate that is not trusted was presented, usually a proxy inspecting HTTPS.
        status_code: The HTTP status of the answer, None when there was none or the protocol is not HTTP.
    """

    url: str
    reachable: bool
    error: str | None = None
    tls_intercepted: bool = False
    status_code: int | None = None


# Socket errors as the system prints them, in plain words.
_PLAIN_ERRORS = {
    "connection refused": "the connection is refused",
    "no route to host": "no route to the host",
    "network is unreachable": "the network is unreachable",
    "name or service not known": "the name does not resolve",
    "temporary failure in name resolution": "the name does not resolve",
    "nodename nor servname provided, or not known": "the name does not resolve",
    "connection reset by peer": "the connection is reset",
}


def format_plain_error(error: str) -> str:
    """An error such as "[Errno 111] Connection refused" in plain words: "the connection is refused"."""
    text = re.sub(r"^\[Errno -?\d+\]\s*", "", error.strip())
    return _PLAIN_ERRORS.get(text.lower(), text)


def describe(error: BaseException) -> str:
    """An error in plain words for the client: never a bare Python class name when there is a message."""
    if isinstance(error, json.JSONDecodeError) is True:
        return "the answer is not valid JSON"
    if isinstance(
        error, (httpx.TimeoutException, requests_exceptions.Timeout, TimeoutError)
    ):
        return "the connection times out"
    message = str(error).strip()
    strerror = getattr(error, "strerror", None)
    if isinstance(error, OSError) is True and isinstance(strerror, str) is True:
        message = str(strerror)
    # e.g. requests' "HTTPConnectionPool(...): Max retries exceeded ... [Errno 111] Connection refused')": the
    # system error is the part that explains it.
    system_errors = re.findall(r"\[Errno -?\d+\] ([^'\")\]]+)", message)
    if len(system_errors) > 0:
        return format_plain_error(system_errors[-1])
    if len(message) == 0:
        if isinstance(error, (httpx.ConnectError, requests_exceptions.ConnectionError)):
            return "could not connect"
        return type(error).__name__
    return format_plain_error(message)


def host_port(url: str) -> str:
    """The host:port of a URL, as written in firewall rules."""
    parsed = urllib.parse.urlparse(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return f"{parsed.hostname}:{port}"


def _is_certificate_error(exception: BaseException) -> bool:
    current: BaseException | None = exception
    while current is not None:
        if isinstance(current, ssl.SSLCertVerificationError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False


def probe_from_host(url: str) -> ProbeResult:
    """Reach a URL from this machine, through the proxy set in the environment if any."""
    try:
        response = httpx.get(url, timeout=PROBE_TIMEOUT_SECONDS, follow_redirects=False)
    except httpx.TimeoutException:
        return ProbeResult(url=url, reachable=False, error="the connection times out")
    except (httpx.InvalidURL, ValueError) as e:
        # An invalid URL, or a proxy set in the environment with a scheme httpx refuses, e.g. HTTPS_PROXY=ftp://proxy:3128.
        return ProbeResult(url=url, reachable=False, error=describe(e))
    except httpx.HTTPError as e:
        if _is_certificate_error(e) is True:
            return ProbeResult(
                url=url,
                reachable=False,
                error="the certificate is not trusted, HTTPS is likely inspected by a proxy",
                tls_intercepted=True,
            )
        return ProbeResult(url=url, reachable=False, error=describe(e))
    return ProbeResult(url=url, reachable=True, status_code=response.status_code)


def probe_tcp(host: str, port: int) -> ProbeResult:
    """Open a TCP connection to a host from this machine, for services that are not HTTP."""
    url = f"tcp://{host}:{port}"
    try:
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT_SECONDS):
            pass
    except TimeoutError:
        return ProbeResult(url=url, reachable=False, error="the connection times out")
    except OSError as e:
        return ProbeResult(
            url=url,
            reachable=False,
            error=format_plain_error(e.strerror or type(e).__name__),
        )
    return ProbeResult(url=url, reachable=True)


class ContainerProbeError(exceptions.OstorlabError):
    """The test container could not run."""


@contextlib.contextmanager
def create_scan_network() -> Iterator[str | None]:
    """A short-lived overlay network built like the one of a scan, removed on exit.

    Scan agents run on an overlay network and reach the outside through docker_gwbridge, not docker0: a firewall
    rule can treat them differently. Yields None when the network cannot be created, e.g. Swarm is not active.
    """
    name = f"ostorlab_doctor_{uuid.uuid4().hex[:12]}"
    try:
        with contextlib.closing(docker.from_env()) as client:
            client.networks.create(
                name=name,
                driver="overlay",
                attachable=True,
                labels={"ostorlab.doctor": "true"},
            )
    except (errors.DockerException, requests_exceptions.RequestException):
        yield None
        return
    try:
        yield name
    finally:
        try:
            with contextlib.closing(docker.from_env()) as client:
                client.networks.get(name).remove()
        except (errors.DockerException, requests_exceptions.RequestException):
            pass


def probe_from_container(
    urls: list[str], network: str | None = None
) -> dict[str, ProbeResult]:
    """Reach URLs from inside a container, the way the scan agents do.

    Certificates are not verified here: this only tests the network path, TLS interception is tested from the host.

    Raises:
        ContainerProbeError: when the test container cannot run.
    """
    if len(urls) == 0:
        return {}
    script = _PROBE_SCRIPT.format(
        timeout=PROBE_TIMEOUT_SECONDS, max_time=PROBE_TIMEOUT_SECONDS * 2
    )
    try:
        with contextlib.closing(docker.from_env()) as client:
            container = client.containers.run(
                PROBE_IMAGE,
                entrypoint=["sh", "-c", script, "sh", *urls],
                network=network,
                detach=True,
            )
            try:
                # Bounded: without a timeout, a container that never ends would hang the doctor.
                container.wait(
                    timeout=len(urls) * PROBE_TIMEOUT_SECONDS * 2
                    + CONTAINER_MARGIN_SECONDS
                )
                output = container.logs(stdout=True, stderr=True).decode(
                    errors="replace"
                )
            finally:
                container.remove(force=True)
    # docker-py lets the timeouts of its HTTP client through as requests errors.
    except (errors.DockerException, requests_exceptions.RequestException) as e:
        raise ContainerProbeError(describe(e)) from e

    results = {}
    for line in output.splitlines():
        code, _, url = line.partition(" ")
        if url not in urls or code.isdigit() is False:
            continue
        exit_code = int(code)
        if exit_code == 0:
            results[url] = ProbeResult(url=url, reachable=True)
        else:
            results[url] = ProbeResult(
                url=url,
                reachable=False,
                error=_CURL_ERRORS.get(exit_code, f"curl exits with code {exit_code}"),
            )
    missing = [url for url in urls if url not in results]
    if len(missing) > 0:
        raise ContainerProbeError(
            f"the test container gave no result for {', '.join(missing)}: {output.strip()}"
        )
    return results


def is_in_container() -> bool:
    """Whether the doctor runs in a container, e.g. the oxo image: it sees the routes and processes of the container, not the machine's."""
    return (
        os.environ.get(auto_updater.OFFICIAL_DOCKER_IMAGE_ENVIRONMENT_VARIABLE)
        == "true"
        or os.path.exists("/.dockerenv") is True
    )
