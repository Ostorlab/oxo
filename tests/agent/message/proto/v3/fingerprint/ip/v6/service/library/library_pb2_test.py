"""Unit tests for the IP v6 library fingerprint protobuf message."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.fingerprint.ip.v6.service.library import (
    library_pb2,
)


def testSerialize_whenCpeIsSet_shouldSerializeAndDeserializeCorrectly() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.ip.v6.service.library",
        {
            "host": "2001:db8::1",
            "mask": "128",
            "port": 80,
            "protocol": "tcp",
            "service": "http",
            "library_type": "web-server",
            "library_name": "nginx",
            "library_version": "1.18.0",
            "detail": "nginx 1.18.0 detected on port 80",
            "cpe": "cpe:2.3:a:nginx:nginx:1.18.0:*:*:*:*:*:*:*",
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.ip.v6.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.cpe == "cpe:2.3:a:nginx:nginx:1.18.0:*:*:*:*:*:*:*"
    assert message.host == "2001:db8::1"
    assert message.port == 80
    assert message.library_name == "nginx"
    assert message.library_version == "1.18.0"


def testSerialize_whenCpeIsAbsent_shouldKeepCpeUnset() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.ip.v6.service.library",
        {"host": "2001:db8::1", "mask": "128", "port": 80, "library_name": "nginx"},
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.ip.v6.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.HasField("cpe") is False
