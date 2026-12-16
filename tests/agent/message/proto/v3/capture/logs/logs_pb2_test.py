"""Unit tests for the logs capture protobuf message."""

from typing import Any

import pytest

from ostorlab.agent.message import message as msg
from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.capture.logs import logs_pb2


@pytest.mark.parametrize(
    ("metadata_field", "metadata"),
    [
        ("android_metadata", {"package_name": "com.example.app"}),
        ("ios_metadata", {"bundle_id": "com.example.app"}),
        ("harmonyos_metadata", {"bundle_name": "com.example.app"}),
    ],
)
def testSerialize_whenAppMetadataSet_shouldKeepTheAppOfTheLogs(
    metadata_field: str, metadata: dict[str, Any]
) -> None:
    raw = serializer.serialize(
        "v3.capture.logs",
        {
            "timestamp": 1.5,
            "level": "INFO",
            "message": "token=abc\nsecond line",
            metadata_field: metadata,
        },
    ).SerializeToString()

    message = msg.Message.from_raw("v3.capture.logs", raw)

    assert message.data["message"] == "token=abc\nsecond line"
    assert message.data[metadata_field] == metadata


def testSerialize_whenAppMetadataAbsent_shouldLeaveItUnset() -> None:
    raw = serializer.serialize(
        "v3.capture.logs",
        {"timestamp": 1.5, "level": "INFO", "message": "token=abc"},
    ).SerializeToString()

    message = serializer.deserialize("v3.capture.logs", raw)

    assert isinstance(message, logs_pb2.Message)
    assert message.message == "token=abc"
    assert message.WhichOneof("metadata_oneof") is None
