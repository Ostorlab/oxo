"""Unit tests for the domain name library fingerprint protobuf message."""

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.fingerprint.domain_name.service.library import (
    library_pb2,
)


def testSerialize_whenArchivedWithPeriod_shouldSerializeAndDeserializeCorrectly() -> (
    None
):
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {
            "name": "proton.me",
            "port": 443,
            "schema": "https",
            "library_name": "Algolia",
            "library_version": "",
            "library_type": "Search engines",
            "detail": "Wappalyzer Detected Algolia on proton.me",
            "captured_at": "2026-11-07T17:23:19Z",
            "period_from": "2026-10-18T05:34:47Z",
            "period_to": "2026-11-19T07:53:09Z",
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.library_name == "Algolia"
    assert message.captured_at == "2026-11-07T17:23:19Z"
    assert message.period_from == "2026-10-18T05:34:47Z"
    assert message.period_to == "2026-11-19T07:53:09Z"


def testSerialize_whenDetectedDuringTheScan_shouldKeepArchiveFieldsUnset() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {"name": "proton.me", "library_name": "Algolia"},
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.HasField("captured_at") is False
    assert message.HasField("period_from") is False
    assert message.HasField("period_to") is False


def testSerialize_whenCpeIsSet_shouldSerializeAndDeserializeCorrectly() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {
            "name": "example.com",
            "port": 443,
            "library_name": "nginx",
            "library_version": "1.18.0",
            "cpe": "cpe:2.3:a:nginx:nginx:1.18.0:*:*:*:*:*:*:*",
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.cpe == "cpe:2.3:a:nginx:nginx:1.18.0:*:*:*:*:*:*:*"
    assert message.library_name == "nginx"
    assert message.library_version == "1.18.0"


def testSerialize_whenCpeIsAbsent_shouldKeepCpeUnset() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {"name": "example.com", "library_name": "nginx"},
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.HasField("cpe") is False


def testSerialize_whenOsCpeIsSet_shouldSerializeAndDeserializeCorrectly() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {
            "name": "example.com",
            "port": 443,
            "library_name": "Apache httpd",
            "library_version": "2.4.6",
            "cpe": "cpe:/a:apache:http_server:2.4.6",
            "os_cpe": "cpe:/o:redhat:enterprise_linux:7",
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.os_cpe == "cpe:/o:redhat:enterprise_linux:7"
    assert message.cpe == "cpe:/a:apache:http_server:2.4.6"


def testSerialize_whenOsCpeIsAbsent_shouldKeepOsCpeUnset() -> None:
    raw = serializer.serialize(
        "v3.fingerprint.domain_name.service.library",
        {"name": "example.com", "library_name": "nginx"},
    ).SerializeToString()

    message = serializer.deserialize("v3.fingerprint.domain_name.service.library", raw)

    assert isinstance(message, library_pb2.Message)
    assert message.HasField("os_cpe") is False
