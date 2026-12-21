"""Tests for vulnz list command."""

import pytest
import pytest_httpx
from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.apis.runners import authenticated_runner
from ostorlab.cli import rootcli
from ostorlab.runtimes.local.models import models


def testOstorlabVulnzListCLI_whenCorrectCommandsAndOptionsProvidedAndRuntimeIsLocal_showsVulnzInfo(
    mocker: plugin.MockerFixture, db_engine_path: str
) -> None:
    """Test oxo vulnz list command with correct commands and options.
    Should show vulnz information.
    """
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create("test")
    assert create_scan_db.id is not None
    vuln_db = models.Vulnerability.create(
        title="MyVuln",
        short_description="Xss",
        description="Javascript Vuln",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )
    result = runner.invoke(
        rootcli.rootcli, ["vulnz", "list", "-s", str(vuln_db.scan_id)]
    )

    assert vuln_db.scan_id is not None
    assert result.exception is None
    assert "MyVuln" in result.output
    assert "High" in result.output
    assert "https://dummy" in result.output


def testOstorlabVulnzListCLI_whenFilterByRiskRatingAndRuntimeIsLocal_showsCorrectResult(
    mocker: plugin.MockerFixture,
    db_engine_path: str,
) -> None:
    """Test oxo vulnz list command with filter by risk rating and runtime is local.
    Should show the correct results."""
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create("test")
    assert create_scan_db.id is not None
    models.Vulnerability.create(
        title="Remote command execution",
        short_description="Remote command execution",
        description="Remote command execution",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )
    models.Vulnerability.create(
        title="List of dynamic code loading API calls",
        short_description="List of dynamic code loading API calls",
        description="List of dynamic code loading API calls",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="INFO",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )
    models.Vulnerability.create(
        title="The application calls the registerReceiver method with the argument flags set to RECEIVER_EXPORTED",
        short_description="The application calls the registerReceiver method with the argument flags set to RECEIVER_EXPORTED",
        description="The application calls the registerReceiver method with the argument flags set to RECEIVER_EXPORTED",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="MEDIUM",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )
    models.Vulnerability.create(
        title="Application is compiled with debug mode disabled",
        short_description="Application is compiled with debug mode disabled",
        description="Application is compiled with debug mode disabled",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="SECURE",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )

    result = runner.invoke(
        rootcli.rootcli,
        ["vulnz", "list", "-s", str(create_scan_db.id), "-r", "HIGH,info"],
    )

    assert result.exception is None
    assert "Scan 1: Found 2 vulnerabilities." in result.output
    assert "High" in result.output
    assert "Info" in result.output
    result_keywords = [
        "List of",
        "dynamic",
        "loading",
        "calls",
        "Remote",
        "command",
        "execution",
    ]
    assert all(word in result.output for word in result_keywords) is True


def testOstorlabVulnzListCLI_whenFilterBySearchAndRuntimeIsLocal_showsCorrectResult(
    mocker: plugin.MockerFixture,
    db_engine_path: str,
) -> None:
    """Test oxo vulnz list command with filter by search and runtime is local.
    Should show the correct results."""
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create("test")
    assert create_scan_db.id is not None
    models.Vulnerability.create(
        title="Remote command execution",
        short_description="Remote command execution",
        description="Remote command execution",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        location={
            "domain_name": {"name": "dummy.co"},
            "metadata": [{"type": "URL", "value": "https://dummy.co/dummy"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )

    result_title = runner.invoke(
        rootcli.rootcli,
        ["vulnz", "list", "-s", str(create_scan_db.id), "-sh", "command"],
    )
    result_tech_detail = runner.invoke(
        rootcli.rootcli,
        ["vulnz", "list", "-s", str(create_scan_db.id), "-sh", "input"],
    )

    assert result_title.exception is None
    assert "Scan 1: Found 1 vulnerabilities." in result_title.output
    assert "High" in result_title.output
    result_keywords = ["Remote", "command", "execution"]
    assert all(word in result_title.output for word in result_keywords) is True
    assert result_tech_detail.exception is None
    assert "Scan 1: Found 1 vulnerabilities." in result_tech_detail.output
    assert "High" in result_tech_detail.output
    result_keywords = ["Remote", "command", "execution"]
    assert all(word in result_tech_detail.output for word in result_keywords) is True


def testOstorlabVulnzListCLI_whenListVulnz_showsVulnzOrderedByRiskRatingByDefault(
    scan_multiple_vulnz_different_risk_ratings: models.Scan,
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo vulnz list command orders vulnerabilities by risk rating."""
    runner = CliRunner()
    table_mock = mocker.patch("ostorlab.cli.console.Console.table")

    result = runner.invoke(
        rootcli.rootcli,
        ["vulnz", "list", "-s", str(scan_multiple_vulnz_different_risk_ratings.id)],
    )

    assert result.exception is None
    risk_ratings = [
        vuln.get("risk_rating").plain
        for vuln in table_mock.call_args_list[0][1].get("data")
    ]
    assert risk_ratings == ["High", "Medium", "Medium", "Low"]


def testOstorlabVulnzListCLI_whenListVulnzOrderByID_showsVulnzOrderedByID(
    scan_multiple_vulnz_different_risk_ratings: models.Scan,
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo vulnz list command orders vulnerabilities by ID."""
    runner = CliRunner()
    table_mock = mocker.patch("ostorlab.cli.console.Console.table")

    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "list",
            "-s",
            str(scan_multiple_vulnz_different_risk_ratings.id),
            "-o",
            "id",
        ],
    )

    assert result.exception is None
    ids = [vuln.get("id") for vuln in table_mock.call_args_list[0][1].get("data")]
    assert ids == ["1", "2", "3", "4"]


def testOstorlabVulnzListCLI_whenListVulnzOrderByTitle_showsVulnzOrderedByTitle(
    scan_multiple_vulnz_different_risk_ratings: models.Scan,
    mocker: plugin.MockerFixture,
) -> None:
    """Test oxo vulnz list command orders vulnerabilities by Title."""
    runner = CliRunner()
    table_mock = mocker.patch("ostorlab.cli.console.Console.table")

    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "list",
            "-s",
            str(scan_multiple_vulnz_different_risk_ratings.id),
            "-o",
            "title",
        ],
    )

    assert result.exception is None
    titles = [vuln.get("title") for vuln in table_mock.call_args_list[0][1].get("data")]
    assert titles == [
        "vulnerability 1",
        "vulnerability 2",
        "vulnerability 3",
        "vulnerability 4",
    ]


def testOstorlabVulnzListCLI_whenListVulnzOrderByInvalidOption_showsErrorMessage(
    scan_multiple_vulnz_different_risk_ratings: models.Scan,
) -> None:
    """Test oxo vulnz list command orders vulnerabilities by Title."""
    runner = CliRunner()

    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "list",
            "-s",
            str(scan_multiple_vulnz_different_risk_ratings.id),
            "-o",
            "invalid",
        ],
    )

    assert result.exception is not None
    assert (
        result.output.replace("\r\n", "\n")
        == """Usage: rootcli vulnz list [OPTIONS]
Try 'rootcli vulnz list --help' for help.

Error: Invalid value for '--order-by' / '-o': 'invalid' is not one of 'risk_rating', 'title', 'id'.
"""
    )


def testVulnzList_whenCloudRuntimeProvided_rejectsItAsInvalidChoice() -> None:
    """The cloud runtime was removed, vulnz rejects it as an invalid runtime choice."""
    runner = CliRunner()

    result = runner.invoke(
        rootcli.rootcli, ["vulnz", "--runtime=cloud", "list", "--scan-id", "4"]
    )

    assert result.exit_code == 2
    assert "'cloud' is not one of" in result.output
