"""Tests for vulnz describe command."""

from unittest import mock

import pytest_httpx
from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.apis.runners import authenticated_runner
from ostorlab.cli import rootcli
from ostorlab.runtimes.local.models import models


def testOstorlabVulnzDescribeCLI_whenCorrectCommandsAndOptionsProvided_showsVulnzInfo(
    mocker: plugin.MockerFixture, db_engine_path: str
) -> None:
    """Test oxo vulnz describe command with correct commands and options.
    Should show vulnz details.
    """
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create("test")
    assert create_scan_db.id is not None
    vuln_db = models.Vulnerability.create(
        title="Secure TLS certificate validation",
        short_description="Application performs proper server certificate validation",
        description="The application performs proper TLS certificate validation.",
        recommendation="The implementation is secure, no recommendation apply.",
        technical_detail="TLS certificate validation was tested dynamically by "
        "intercepting traffic and presenting an invalid "
        "certificate. The application refuses to complete TLS "
        "negotiation when the certificate is not signed by "
        "valid authority.",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "android_store": {"package_name": "a.b.c"},
            "metadata": [{"type": "CODE_LOCATION", "value": "dir/file.js:41"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )

    result = runner.invoke(
        rootcli.rootcli, ["vulnz", "describe", "-v", str(vuln_db.id)]
    )

    assert vuln_db.scan_id is not None
    assert result.exception is None
    assert "The application performs" in result.output
    assert "TLS certificate validation" in result.output
    assert "a.b.c" in result.output


def testOstorlabVulnzDescribeCLI_whenVulnHasExploitationAndPostExploitationDetails_showsVulnzInfo(
    mocker: mock.MagicMock, db_engine_path: str
) -> None:
    """Test oxo vulnz describe command with Vulnerability that has exploitation and post exploitation details.
    Should show vulnz details.
    """
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create("test")
    assert create_scan_db.id is not None
    vuln_db = models.Vulnerability.create(
        title="Secure TLS certificate validation",
        short_description="Application performs proper server certificate validation",
        description="The application performs proper TLS certificate validation.",
        recommendation="The implementation is secure, no recommendation apply.",
        technical_detail="TLS certificate validation was tested dynamically by "
        "intercepting traffic and presenting an invalid "
        "certificate. The application refuses to complete TLS "
        "negotiation when the certificate is not signed by "
        "valid authority.",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "android_store": {"package_name": "a.b.c"},
            "metadata": [{"type": "CODE_LOCATION", "value": "dir/file.js:41"}],
        },
        scan_id=create_scan_db.id,
        references=[],
        exploitation_detail="Exploitation details",
        post_exploitation_detail="Post Exploitation details",
    )

    result = runner.invoke(
        rootcli.rootcli, ["vulnz", "describe", "-v", str(vuln_db.id)]
    )

    assert vuln_db.scan_id is not None
    assert result.exception is None
    assert "Exploitation details" in result.output
    assert "Post Exploitation details" in result.output
