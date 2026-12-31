"""Utils to handle IP operations."""

import contextlib
import ipaddress
import socket

import docker
import requests
from docker import errors


def _get_swarm_node_address() -> str | None:
    """Address of the machine as known by the Docker swarm.

    Returns:
        The swarm node address, None when Docker cannot be reached or has no usable node address.
    """
    try:
        with contextlib.closing(docker.from_env()) as client:
            swarm = client.info().get("Swarm") or {}
    except (errors.DockerException, requests.exceptions.RequestException):
        return None
    node_address: str = swarm.get("NodeAddr", "")
    if node_address == "":
        return None
    address = ipaddress.ip_address(node_address)
    if address.is_loopback is True or address.is_unspecified is True:
        return None
    return node_address


def get_ip() -> str | None:
    """Returns the machine IP address.

    The Docker swarm node address is preferred, as the host name of a container resolves to the address of the
    container. The address of the host name is used when there is no usable node address.
    """
    node_address = _get_swarm_node_address()
    if node_address is not None:
        return node_address
    return socket.gethostbyname(socket.gethostname())
