"""Unit tests for the v3.report.risk.domain_name message."""

from typing import Any

import pytest

from ostorlab.agent.message import message
from ostorlab.agent.message import serializer

RISK: dict[str, Any] = {
    "domain_name": {
        "name": "example.com",
    },
    "description": "Vulnerable component",
    "rating": "HIGH",
}


def testMessage_whenSelectorIsRiskDomainName_shouldGiveSameDataAsRiskSelector() -> None:
    """The message carries the same data as v3.report.risk."""
    selector = "v3.report.risk.domain_name"

    asset_message = message.Message.from_raw(
        selector, message.Message.from_data(selector, RISK).raw
    )
    risk_message = message.Message.from_raw(
        "v3.report.risk", message.Message.from_data("v3.report.risk", RISK).raw
    )

    assert asset_message.data == RISK
    assert asset_message.data == risk_message.data


def testMessage_whenRiskDomainNameHasAnotherAsset_shouldRaise() -> None:
    """The message only accepts a domain name."""
    other_risk = {
        "link": {"url": "https://example.com/login", "method": "POST"},
        "description": "Vulnerable component",
        "rating": "HIGH",
    }

    with pytest.raises(serializer.SerializationError):
        message.Message.from_data("v3.report.risk.domain_name", other_risk)
