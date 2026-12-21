"""Checks that the scanner reaches the platform and the targets the platform asks about."""

import datetime
import ipaddress
import socket
import threading
import time
from typing import Any
from urllib import parse

import httpx

# Agent images are named `ostorlab/agent_...` with no registry host, so Docker pulls them from Docker Hub.
CONTAINER_REGISTRY_URL = "https://registry-1.docker.io/v2/"
# A guess, not measured: long enough for a slow network, short enough for a task with many targets.
CHECK_TIMEOUT = datetime.timedelta(seconds=10)
DEFAULT_PORTS = {"http": 80, "https": 443}


def _url_host(host: str) -> str:
    try:
        if ipaddress.ip_address(host).version == 6:
            return f"[{host}]"
    except ValueError:
        pass
    return host


def _resolve(host: str, outcome: list[list[str] | Exception]) -> None:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        outcome.append(sorted({str(info[4][0]) for info in infos}))
    # A host the idna codec cannot encode, like `example..com`, raises UnicodeError, a ValueError.
    except (OSError, ValueError) as e:
        outcome.append(e)


def _check_dns(host: str) -> dict[str, Any]:
    started = time.monotonic()
    outcome: list[list[str] | Exception] = []
    # getaddrinfo has no timeout and cannot be cancelled, so the caller stops waiting at the deadline.
    resolver = threading.Thread(target=_resolve, args=(host, outcome), daemon=True)
    resolver.start()
    resolver.join(timeout=CHECK_TIMEOUT.total_seconds())
    if len(outcome) == 0:
        return _failed("dns", started, _deadline_error())
    addresses = outcome[0]
    if isinstance(addresses, Exception):
        return _failed("dns", started, addresses)
    return _passed("dns", started, addresses=addresses)


def _deadline_error() -> TimeoutError:
    return TimeoutError(f"No answer within {CHECK_TIMEOUT.total_seconds()} seconds.")


def _check_tcp(host: str, port: int) -> dict[str, Any]:
    started = time.monotonic()
    try:
        with socket.create_connection(
            (host, port), timeout=CHECK_TIMEOUT.total_seconds()
        ):
            pass
    except (OSError, ValueError) as e:
        return _failed("tcp", started, e, port=port)
    return _passed("tcp", started, port=port)


def _request_status(
    client: httpx.Client, url: str, outcome: list[int | Exception]
) -> None:
    try:
        # Only the status line and headers are read; closing the stream skips the body.
        with client.stream("GET", url) as response:
            outcome.append(response.status_code)
    # Runs in its own thread: any error must become the check's result, never a thread traceback.
    except Exception as e:  # noqa: BLE001
        outcome.append(e)


def _check_http(url: str) -> dict[str, Any]:
    started = time.monotonic()
    outcome: list[int | Exception] = []
    client = httpx.Client(timeout=CHECK_TIMEOUT.total_seconds())
    # httpx timeouts are per network operation, so a server dripping bytes needs a deadline on top.
    request = threading.Thread(
        target=_request_status, args=(client, url, outcome), daemon=True
    )
    request.start()
    request.join(timeout=CHECK_TIMEOUT.total_seconds())
    # Closing the client closes its socket, so a request still in flight fails on its next read.
    client.close()
    if len(outcome) == 0:
        return _failed("http", started, _deadline_error(), url=url)
    status_code = outcome[0]
    if isinstance(status_code, Exception):
        return _failed("http", started, status_code, url=url)
    check = _passed("http", started, url=url, status_code=status_code)
    if status_code >= 500:
        check["ok"] = False
        check["error"] = f"Server error {status_code}."
    return check


def _passed(name: str, started: float, **details: Any) -> dict[str, Any]:
    return {
        "check": name,
        "ok": True,
        "error": None,
        "duration_seconds": round(time.monotonic() - started, 3),
        **details,
    }


def _failed(
    name: str, started: float, error: BaseException, **details: Any
) -> dict[str, Any]:
    return {
        "check": name,
        "ok": False,
        "error": f"{type(error).__name__}: {error}",
        "duration_seconds": round(time.monotonic() - started, 3),
        **details,
    }


def _check_url(url: str) -> list[dict[str, Any]]:
    try:
        parsed = parse.urlsplit(url)
    except ValueError as e:
        return [_failed("dns", time.monotonic(), e)]
    host = parsed.hostname
    if host is None:
        return [_failed("dns", time.monotonic(), ValueError(f"No host in {url}."))]
    try:
        port = parsed.port or DEFAULT_PORTS.get(parsed.scheme)
    except ValueError as e:
        return [_failed("tcp", time.monotonic(), e)]
    checks = [_check_dns(host)]
    if port is not None:
        checks.append(_check_tcp(host, port))
    if parsed.scheme in DEFAULT_PORTS:
        checks.append(_check_http(url))
    return checks


def _check_host(host: str) -> list[dict[str, Any]]:
    checks = [_check_dns(host)]
    for scheme, port in DEFAULT_PORTS.items():
        tcp_check = _check_tcp(host, port)
        checks.append(tcp_check)
        if tcp_check["ok"] is True:
            checks.append(_check_http(f"{scheme}://{_url_host(host)}"))
    return checks


def check_target(target: str) -> dict[str, Any]:
    """Resolve the target, connect to its port, and request it over HTTP(S).

    A URL is checked on its own port; a bare host or IP on ports 80 and 443, with an HTTP(S) request
    on each port that accepts the connection.
    """
    target = target.strip()
    if target == "":
        return {
            "target": target,
            "checks": [_failed("dns", time.monotonic(), ValueError("Empty target."))],
        }
    checks = _check_url(target) if "://" in target else _check_host(target)
    return {"target": target, "checks": checks}


def check_platform(endpoints: dict[str, str]) -> list[dict[str, Any]]:
    """Check each named platform endpoint URL is resolved, connected to and answers over HTTPS."""
    return [
        {"name": name, "url": url, "checks": _check_url(url)}
        for name, url in endpoints.items()
    ]


def run_reachability(
    platform_endpoints: dict[str, str], targets: list[str]
) -> dict[str, Any]:
    return {
        "platform": check_platform(platform_endpoints),
        "targets": [check_target(target) for target in targets],
    }


def is_successful(result: dict[str, Any]) -> bool:
    """A reachability task succeeds when the platform is reachable, whatever the targets answer."""
    return all(
        check["ok"] is True
        for endpoint in result["platform"]
        for check in endpoint["checks"]
    )
