"""Shared fixtures of the doctor tests."""

import pytest
from pytest_mock import plugin


@pytest.fixture(autouse=True)
def _mock_api_probe(mocker: plugin.MockerFixture) -> None:
    """The Ostorlab APIs answer, unless a test says otherwise: no real network in unit tests."""
    mocker.patch(
        "ostorlab.doctor.account_check.find_unreachable_api", return_value=None
    )
