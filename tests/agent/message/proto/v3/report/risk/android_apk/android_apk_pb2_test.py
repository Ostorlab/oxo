"""Unit tests for the v3.report.risk.android_apk message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer
from ostorlab.agent.message.proto.v3.report.risk import risk_pb2
from ostorlab.agent.message.proto.v3.report.risk.android_apk import android_apk_pb2

RISK: dict[str, Any] = {
    "android_apk": {
        "content": b"\x7fsample-bytes",
        "path": "/tmp/sample.bin",
        "content_url": "https://storage.example.com/sample.bin",
        "android_metadata": {"package_name": "com.example.app"},
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskAndroidApk_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.android_apk"

    asset = serializer.serialize(selector, RISK)
    parent = serializer.serialize("v3.report.risk", RISK)
    assert isinstance(asset, android_apk_pb2.Message)
    assert isinstance(parent, risk_pb2.Message)

    asset_raw = asset.SerializeToString()
    parent_raw = parent.SerializeToString()
    assert message.Message.from_raw(selector, asset_raw).data == RISK
    assert message.Message.from_raw("v3.report.risk", asset_raw).data == RISK
    assert message.Message.from_raw(selector, parent_raw).data == RISK


def testMessage_whenRiskAndroidApkHasAnotherAsset_shouldRaise() -> None:
    """The message only accepts an Android APK."""
    other_risk = {
        "domain_name": {"name": "example.com"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.android_apk", other_risk)


def testMessage_whenRiskAssetSelectorIsMisspelled_shouldRaise() -> None:
    """A selector without its own message type is rejected."""
    with pytest.raises(serializer.NoMatchingPackageNameError):
        message.Message.from_data("v3.report.risk.android_akp", RISK)


def testSerialize_whenSelectorIsRisk_shouldStillUseRiskMessage() -> None:
    """The asset message does not make v3.report.risk ambiguous."""
    serialized = serializer.serialize("v3.report.risk", RISK)

    assert isinstance(serialized, risk_pb2.Message)
