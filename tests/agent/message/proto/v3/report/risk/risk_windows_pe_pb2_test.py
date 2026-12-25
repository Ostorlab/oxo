"""Unit tests for the v3.report.risk.windows_pe message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer

RISK: dict[str, Any] = {
    "windows_pe": {
        "content": b"\x7fsample-bytes",
        "path": "/tmp/sample.bin",
        "content_url": "https://storage.example.com/sample.bin",
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskWindowsPe_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.windows_pe"

    asset_message = message.Message.from_raw(
        selector, message.Message.from_data(selector, RISK).raw
    )
    risk_message = message.Message.from_raw(
        "v3.report.risk", message.Message.from_data("v3.report.risk", RISK).raw
    )

    assert asset_message.data == RISK
    assert asset_message.data == risk_message.data


def testMessage_whenRiskWindowsPeHasAnotherAsset_shouldRaise() -> None:
    """The message only accepts a Windows PE binary."""
    other_risk = {
        "domain_name": {"name": "example.com"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.windows_pe", other_risk)
