"""Checks that the scanner reaches the platform and the targets the platform asks about."""

import datetime
import functools
import ipaddress
import queue
import re
import socket
import threading
import time
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from concurrent import futures
from typing import Any
from typing import TypedDict
from typing import TypeVar
from typing import Unpack
from urllib import parse
from urllib import request as urllib_request

import httpx

# Agent images are named `ostorlab/agent_...` with no registry host, so Docker pulls them from Docker Hub.
CONTAINER_REGISTRY_URL = "https://registry-1.docker.io/v2/"
# A guess, not measured: long enough for a slow network, short enough for a task with many targets.
CHECK_TIMEOUT = datetime.timedelta(seconds=10)
# Guesses, not measured: enough threads for 100 unreachable targets to finish in a few minutes, and a
# deadline well under the 15 minutes after which the platform fails a running task.
MAX_CONCURRENT_CHECKS = 20
TASK_TIMEOUT = datetime.timedelta(minutes=5)
STOP_POLL = datetime.timedelta(milliseconds=500)
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_PORT = 65535
# `10.0.0.5:5432` or `[fd00::5]:5432`. A bare IPv6 address, which has several colons, does not match.
HOST_AND_PORT = re.compile(r"(?P<host>\[[^\]]+\]|[^:]+):(?P<port>\d+)")


class CheckDetails(TypedDict, total=False):
    addresses: list[str]
    port: int
    url: str
    status_code: int


class Check(CheckDetails):
    check: str
    ok: bool
    error: str | None
    duration_seconds: float


class EndpointResult(TypedDict):
    name: str
    url: str
    checks: list[Check]


class TargetResult(TypedDict):
    target: str
    checks: list[Check]


class ReachabilityResult(TypedDict):
    platform: list[EndpointResult]
    targets: list[TargetResult]


CheckResult = TypeVar("CheckResult", EndpointResult, TargetResult)
PendingCheck = tuple[futures.Future[Any], Callable[[], Any]]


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
        # In the order of the resolver, the one in which the scans try the addresses too.
        outcome.append(list(dict.fromkeys(str(info[4][0]) for info in infos)))
    # A host the idna codec cannot encode, like `example..com`, raises UnicodeError, a ValueError.
    except (OSError, ValueError) as e:
        outcome.append(e)


def _check_dns(host: str) -> Check:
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


def _check_tcp(dns_check: Check, port: int) -> Check:
    """Connect to the addresses the DNS check resolved, so the probe never resolves the host again."""
    started = time.monotonic()
    if dns_check["ok"] is not True:
        return _failed("tcp", started, dns_check["error"] or "No address.", port=port)
    deadline = started + CHECK_TIMEOUT.total_seconds()
    error: BaseException = OSError("No address to connect to.")
    addresses = dns_check.get("addresses", [])
    for tried, address in enumerate(addresses):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            error = _deadline_error()
            break
        # A share of the time, so an address that does not answer leaves some to the next ones.
        timeout = remaining / (len(addresses) - tried)
        try:
            with socket.create_connection((address, port), timeout=timeout):
                return _passed("tcp", started, port=port)
        except (OSError, ValueError) as e:
            error = e
    return _failed("tcp", started, error, port=port)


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


def _check_http(url: str, is_platform: bool, proxy: str | None = None) -> Check:
    started = time.monotonic()
    outcome: list[int | Exception] = []
    # Internal targets often have a self-signed certificate, which does not make them unreachable.
    # The explicit transport stops httpx from reading proxies from the environment on its own, so the
    # request takes the proxy `_proxy_url` chose; trust_env still loads SSL_CERT_FILE for the platform.
    try:
        transport = httpx.HTTPTransport(
            verify=is_platform, trust_env=is_platform, proxy=proxy
        )
    # An unknown proxy scheme raises ValueError, a SOCKS proxy without socksio ImportError, and an
    # SSL_CERT_FILE that cannot be read OSError.
    except (ValueError, ImportError, OSError, httpx.InvalidURL) as e:
        return _failed("http", started, _without_credentials(e), url=url)
    with httpx.Client(
        timeout=CHECK_TIMEOUT.total_seconds(), trust_env=False, transport=transport
    ) as client:
        # httpx timeouts are per network operation, so a server dripping bytes needs a deadline on top.
        # A request still blocked on a read when the client closes is not interrupted: its daemon
        # thread lingers until the per-read timeout, but the check stops waiting for it here.
        request = threading.Thread(
            target=_request_status, args=(client, url, outcome), daemon=True
        )
        request.start()
        request.join(timeout=CHECK_TIMEOUT.total_seconds())
    if len(outcome) == 0:
        return _failed("http", started, _deadline_error(), url=url)
    status_code = outcome[0]
    if isinstance(status_code, Exception):
        return _failed("http", started, status_code, url=url)
    check = _passed("http", started, url=url, status_code=status_code)
    if status_code >= 500:
        check["ok"] = False
        check["error"] = f"Server error {status_code}."
    # A plain http request goes through the proxy unchanged, so its own 407 comes back as the status.
    elif status_code == httpx.codes.PROXY_AUTHENTICATION_REQUIRED:
        check["ok"] = False
        check["error"] = f"Proxy authentication required {status_code}."
    return check


def _without_credentials(error: Exception) -> str:
    """The error text with the user and password removed from any URL in it, like a proxy's."""
    return re.sub(r"(?<=://)[^/@\s]*@", "", f"{type(error).__name__}: {error}")


def _passed(name: str, started: float, **details: Unpack[CheckDetails]) -> Check:
    return {
        "check": name,
        "ok": True,
        "error": None,
        "duration_seconds": round(time.monotonic() - started, 3),
        **details,
    }


def _failed(
    name: str,
    started: float,
    error: BaseException | str,
    **details: Unpack[CheckDetails],
) -> Check:
    return {
        "check": name,
        "ok": False,
        "error": error
        if isinstance(error, str)
        else f"{type(error).__name__}: {error}",
        "duration_seconds": round(time.monotonic() - started, 3),
        **details,
    }


def _proxy_url(scheme: str, host: str, port: int | None) -> str | None:
    """The environment proxy for the URL, or None when there is none or NO_PROXY covers the host."""
    proxies = urllib_request.getproxies()
    proxy = proxies.get(scheme, proxies.get("all"))
    if proxy is None or urllib_request.proxy_bypass(f"{host}:{port}"):
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


def _check_url(url: str, is_platform: bool) -> list[Check]:
    try:
        parsed = parse.urlsplit(url)
    except ValueError as e:
        return [_failed("dns", time.monotonic(), e)]
    host = parsed.hostname
    if host is None:
        return [_failed("dns", time.monotonic(), ValueError(f"No host in {url}."))]
    try:
        port = parsed.port
    except ValueError as e:
        return [_failed("tcp", time.monotonic(), e)]
    if port is None:
        port = DEFAULT_PORTS.get(parsed.scheme)
    # httpx would request the default port of the scheme instead.
    elif port == 0:
        return [_port_out_of_range(port)]
    # Scans connect to their targets directly, so only the platform goes through the environment proxy.
    proxy = _proxy_url(parsed.scheme, host, port) if is_platform is True else None
    checks: list[Check] = []
    # Behind a proxy the scanner may neither resolve nor connect to the platform itself, and never has to.
    if proxy is None:
        dns_check = _check_dns(host)
        checks.append(dns_check)
        if port is not None:
            checks.append(_check_tcp(dns_check, port))
    if parsed.scheme not in DEFAULT_PORTS:
        unsupported = ValueError(f"Unsupported scheme {parsed.scheme!r}.")
        checks.append(_failed("http", time.monotonic(), unsupported, url=url))
    elif len(checks) > 0 and checks[-1]["ok"] is False:
        # A request would resolve the host and connect to it again.
        error = checks[-1]["error"] or "Not connected."
        checks.append(_failed("http", time.monotonic(), error, url=url))
    else:
        checks.append(_check_http(url, is_platform=is_platform, proxy=proxy))
    return checks


def _without_brackets(host: str) -> str:
    return host[1:-1] if host.startswith("[") and host.endswith("]") else host


def _port_out_of_range(port: int) -> Check:
    error = ValueError(f"Port {port} is out of range.")
    return _failed("tcp", time.monotonic(), error)


def _check_port(host: str, port: int) -> list[Check]:
    if port == 0 or port > MAX_PORT:
        return [_port_out_of_range(port)]
    dns_check = _check_dns(host)
    return [dns_check, _check_tcp(dns_check, port)]


def _check_host(host: str) -> list[Check]:
    dns_check = _check_dns(host)
    checks = [dns_check]
    for scheme, port in DEFAULT_PORTS.items():
        tcp_check = _check_tcp(dns_check, port)
        checks.append(tcp_check)
        if tcp_check["ok"] is True:
            url = f"{scheme}://{_url_host(host)}"
            checks.append(_check_http(url, is_platform=False))
    return checks


def check_target(target: str) -> TargetResult:
    """Resolve the target, connect to its port, and request it over HTTP(S).

    A URL is checked on its own port; a bare host or IP on ports 80 and 443, with an HTTP(S) request
    on each port that accepts the connection. With `host:port`, what listens on the port is unknown,
    so the check stops at the connection.
    """
    target = target.strip()
    if target == "":
        return {
            "target": target,
            "checks": [_failed("dns", time.monotonic(), ValueError("Empty target."))],
        }
    host_and_port = HOST_AND_PORT.fullmatch(target)
    if "://" in target:
        checks = _check_url(target, is_platform=False)
    elif host_and_port is not None:
        checks = _check_port(
            _without_brackets(host_and_port["host"]), int(host_and_port["port"])
        )
    else:
        checks = _check_host(_without_brackets(target))
    return {"target": target, "checks": checks}


def check_endpoint(name: str, url: str) -> EndpointResult:
    """Check the named platform endpoint URL is resolved, connected to and answers over HTTPS.

    When a proxy applies to the URL, only the HTTPS request is checked, through that proxy.
    """
    return {"name": name, "url": url, "checks": _check_url(url, is_platform=True)}


def _run_checks(
    pending: queue.SimpleQueue[PendingCheck],
    ended: threading.Event,
    stopped: threading.Event,
) -> None:
    while ended.is_set() is False and stopped.is_set() is False:
        try:
            future, check = pending.get_nowait()
        except queue.Empty:
            return
        try:
            future.set_result(check())
        # Runs in its own thread: the error is raised again where the result is read.
        except Exception as e:  # noqa: BLE001
            ended.set()
            future.set_exception(e)


def _wait(
    results: list[futures.Future[Any]], deadline: float, stopped: threading.Event
) -> None:
    """Wait for all the results, or until one raised, the deadline passed or the scanner stopped."""
    while stopped.is_set() is False and (remaining := deadline - time.monotonic()) > 0:
        done, not_done = futures.wait(
            results,
            timeout=min(remaining, STOP_POLL.total_seconds()),
            return_when=futures.FIRST_EXCEPTION,
        )
        if len(not_done) == 0 or any(result.exception() is not None for result in done):
            return


def _not_checked(started: float, stopped: threading.Event) -> list[Check]:
    if stopped.is_set() is True:
        return [_failed("dns", started, "Not checked: the scanner stopped.")]
    error = TimeoutError(
        f"Not checked within the {TASK_TIMEOUT.total_seconds():.0f} seconds allowed for the task."
    )
    return [_failed("dns", started, error)]


def _finished_or(
    future: futures.Future[CheckResult], unchecked: CheckResult
) -> CheckResult:
    if future.done() is True:
        return future.result()
    return unchecked


def run_reachability(
    platform_endpoints: Mapping[str, str],
    targets: Sequence[str],
    stopped: threading.Event | None = None,
) -> ReachabilityResult:
    """Check the platform endpoints and the targets concurrently, until the task deadline or the stopped event.

    What is not checked by then is reported as a failed check.
    """
    if stopped is None:
        stopped = threading.Event()
    started = time.monotonic()
    # The checks start in this order, so the platform endpoints never wait for the targets.
    platform_results: list[futures.Future[EndpointResult]] = [
        futures.Future() for _ in platform_endpoints
    ]
    target_results: list[futures.Future[TargetResult]] = [
        futures.Future() for _ in targets
    ]
    pending: queue.SimpleQueue[PendingCheck] = queue.SimpleQueue()
    for result, (name, url) in zip(platform_results, platform_endpoints.items()):
        pending.put((result, functools.partial(check_endpoint, name, url)))
    for target_result, target in zip(target_results, targets):
        pending.put((target_result, functools.partial(check_target, target)))
    ended = threading.Event()
    # Daemon threads, unlike those of ThreadPoolExecutor, do not hold back the exit of the scanner.
    for _ in range(min(MAX_CONCURRENT_CHECKS, pending.qsize())):
        threading.Thread(
            target=_run_checks,
            args=(pending, ended, stopped),
            daemon=True,
        ).start()
    _wait(
        [*platform_results, *target_results],
        deadline=started + TASK_TIMEOUT.total_seconds(),
        stopped=stopped,
    )
    ended.set()
    return {
        "platform": [
            _finished_or(
                result,
                EndpointResult(
                    name=name, url=url, checks=_not_checked(started, stopped)
                ),
            )
            for result, (name, url) in zip(platform_results, platform_endpoints.items())
        ],
        "targets": [
            _finished_or(
                result,
                TargetResult(
                    target=target.strip(), checks=_not_checked(started, stopped)
                ),
            )
            for result, target in zip(target_results, targets)
        ],
    }


def is_successful(result: ReachabilityResult) -> bool:
    """A reachability task succeeds when the platform is reachable, whatever the targets answer."""
    return len(result["platform"]) > 0 and all(
        check["ok"] is True
        for endpoint in result["platform"]
        for check in endpoint["checks"]
    )
