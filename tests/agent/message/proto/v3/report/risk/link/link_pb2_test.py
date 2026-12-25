"""Unit tests for the v3.report.risk.link message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.report.risk import risk_pb2
from ostorlab.agent.message.proto.v3.report.risk.link import link_pb2

RISK: dict[str, Any] = {
    "link": {
        "url": "https://example.com/login",
        "method": "POST",
        "body": b"user=test",
        "extra_headers": [{"name": "X-Test", "value": "1"}],
        "cookies": [{"name": "session", "value": "abc"}],
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskLink_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.link"

    asset = serializer.serialize(selector, RISK)
    parent = serializer.serialize("v3.report.risk", RISK)
    assert isinstance(asset, link_pb2.Message)
    assert isinstance(parent, risk_pb2.Message)

    asset_raw = asset.SerializeToString()
    parent_raw = parent.SerializeToString()
    assert message.Message.from_raw(selector, asset_raw).data == RISK
    assert message.Message.from_raw("v3.report.risk", asset_raw).data == RISK
    assert message.Message.from_raw(selector, parent_raw).data == RISK


def testMessage_whenRiskLinkHasAnotherAsset_shouldRaise() -> None:
    """The message only accepts a link."""
    other_risk = {
        "domain_name": {"name": "example.com"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.link", other_risk)
