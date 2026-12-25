"""Unit tests for the v3.report.risk.ipv6 message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer

RISK: dict[str, Any] = {
    "ipv6": {
        "host": "2001:db8::1",
        "mask": "128",
        "version": 6,
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskIpv6_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.ipv6"

    asset_message = message.Message.from_raw(
        selector, message.Message.from_data(selector, RISK).raw
    )
    risk_message = message.Message.from_raw(
        "v3.report.risk", message.Message.from_data("v3.report.risk", RISK).raw
    )

    assert asset_message.data == RISK
    assert asset_message.data == risk_message.data


def testMessage_whenRiskIpv6HasAnotherAsset_shouldRaise() -> None:
    """The message only accepts an IPv6 address."""
    other_risk = {
        "domain_name": {"name": "example.com"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.ipv6", other_risk)
