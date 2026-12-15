"""Unit tests for the API endpoint asset protobuf message."""

import json

from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.asset.api_endpoint import api_endpoint_pb2


def testSerialize_whenAllFieldsSet_shouldSerializeAndDeserializeCorrectly() -> None:
    request_schema = json.dumps(
        {"type": "object", "properties": {"name": {"type": "string"}}}
    ).encode()
    response_schema = json.dumps(
        {"type": "object", "properties": {"id": {"type": "integer"}}}
    ).encode()

    raw = serializer.serialize(
        "v3.asset.api_endpoint",
        {
            "technology": "rest",
            "method": "POST",
            "url": "https://api.example.com/users/{username}",
            "function_name": "updateUser",
            "request_schema": request_schema,
            "response_schema": response_schema,
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.asset.api_endpoint", raw)

    assert isinstance(message, api_endpoint_pb2.Message)
    assert message.technology == "rest"
    assert message.method == "POST"
    assert message.url == "https://api.example.com/users/{username}"
    assert message.function_name == "updateUser"
    assert json.loads(message.request_schema) == {
        "type": "object",
        "properties": {"name": {"type": "string"}},
    }
    assert json.loads(message.response_schema) == {
        "type": "object",
        "properties": {"id": {"type": "integer"}},
    }


def testSerialize_whenOnlyGraphqlOperationSet_shouldLeaveSchemasUnset() -> None:
    raw = serializer.serialize(
        "v3.asset.api_endpoint",
        {
            "technology": "graphql",
            "method": "POST",
            "url": "https://api.example.com/graphql",
            "function_name": "viewer",
        },
    ).SerializeToString()

    message = serializer.deserialize("v3.asset.api_endpoint", raw)

    assert isinstance(message, api_endpoint_pb2.Message)
    assert message.technology == "graphql"
    assert message.function_name == "viewer"
    assert message.HasField("request_schema") is False
    assert message.HasField("response_schema") is False
