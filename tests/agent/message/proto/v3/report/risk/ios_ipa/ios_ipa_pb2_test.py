"""Unit tests for the v3.report.risk.ios_ipa message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.report.risk import risk_pb2
from ostorlab.agent.message.proto.v3.report.risk.ios_ipa import ios_ipa_pb2

RISK: dict[str, Any] = {
    "ios_ipa": {
        "content": b"\x7fsample-bytes",
        "path": "/tmp/sample.bin",
        "content_url": "https://storage.example.com/sample.bin",
        "ios_metadata": {"bundle_id": "com.example.app"},
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskIosIpa_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.ios_ipa"

    asset = serializer.serialize(selector, RISK)
    parent = serializer.serialize("v3.report.risk", RISK)
    assert isinstance(asset, ios_ipa_pb2.Message)
    assert isinstance(parent, risk_pb2.Message)

    asset_raw = asset.SerializeToString()
    parent_raw = parent.SerializeToString()
    assert message.Message.from_raw(selector, asset_raw).data == RISK
    assert message.Message.from_raw("v3.report.risk", asset_raw).data == RISK
    assert message.Message.from_raw(selector, parent_raw).data == RISK


def testMessage_whenRiskIosIpaHasAnotherAsset_shouldRaise() -> None:
    """The message only accepts an iOS IPA."""
    other_risk = {
        "domain_name": {"name": "example.com"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.ios_ipa", other_risk)
