from ostorlab.agent.message import message as agent_message


def testMessageFromData_whenDetailsProvided_roundTrips() -> None:
    data = {
        "host": "10.0.0.1",
        "version": 4,
        "port": 80,
        "protocol": "tcp",
        "state": "open",
        "service": "http",
        "details": [
            {"script": "http-title", "output": "Example Domain"},
            {"script": "http-server-header", "output": "nginx"},
        ],
    }

    serialized = agent_message.Message.from_data("v3.asset.ip.v4.port.service", data)
    deserialized = agent_message.Message.from_raw(
        "v3.asset.ip.v4.port.service", serialized.raw
    )

    assert deserialized.data == data


def testMessageFromData_whenDetailHasOnlyScript_omitsOutput() -> None:
    data = {
        "host": "10.0.0.1",
        "version": 4,
        "port": 80,
        "details": [{"script": "http-title"}],
    }

    serialized = agent_message.Message.from_data("v3.asset.ip.v4.port.service", data)
    deserialized = agent_message.Message.from_raw(
        "v3.asset.ip.v4.port.service", serialized.raw
    )

    assert deserialized.data["details"] == [{"script": "http-title"}]


def testMessageFromData_whenNoDetails_roundTripsWithoutDetailsKey() -> None:
    data = {
        "host": "10.0.0.1",
        "version": 4,
        "port": 80,
        "protocol": "tcp",
        "state": "open",
        "service": "http",
    }

    serialized = agent_message.Message.from_data("v3.asset.ip.v4.port.service", data)
    deserialized = agent_message.Message.from_raw(
        "v3.asset.ip.v4.port.service", serialized.raw
    )

    assert deserialized.data == data
    assert "details" not in deserialized.data
