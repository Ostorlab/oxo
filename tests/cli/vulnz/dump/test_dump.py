"""Unittest for vulnz dump command."""

import csv
import json
import pathlib

import _pytest._py.path
import pytest_httpx
from click.testing import CliRunner
from pytest_mock import plugin

from ostorlab.apis.runners import authenticated_runner
from ostorlab.cli import rootcli
from ostorlab.runtimes.local.models import models


def testVulnzDump_whenOptionsAreValid_jsonOutputFileIsCreated(
    mocker: plugin.MockerFixture,
    tmpdir: _pytest._py.path.LocalPath,
    db_engine_path: str,
) -> None:
    """Test oxo vulnz dump command with correct commands and options.
    Should create a json file with the vulnerabilities.

    tmpdir : pytest fixture for temporary paths & files.
    """

    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create(title="test")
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
            "android_store": {"package_name": "a.b.c"},
            "metadata": [{"type": "CODE_LOCATION", "value": "dir/file.js:41"}],
        },
        scan_id=create_scan_db.id,
        references=[],
    )
    models.Vulnerability.create(
        title="OtherVuln",
        short_description="Xss",
        description="Javascript Vuln",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="HIGH",
        cvss_v3_vector="5:6:7",
        dna="121312",
        scan_id=create_scan_db.id,
        references=[],
    )
    output_file = pathlib.Path(tmpdir) / "output.jsonl"

    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "dump",
            "-s",
            str(vuln_db.scan_id),
            "-o",
            str(output_file),
            "-f",
            "jsonl",
        ],
    )

    assert result.exception is None
    assert "Vulnerabilities saved" in result.output
    with open(output_file, "r", encoding="utf-8") as f:
        data = []
        for obj in f:
            data.append(json.loads(obj))
    assert data[0]["id"] == 1
    assert data[0]["risk_rating"] == "High"
    assert data[0]["cvss_v3_vector"] == "5:6:7"
    assert data[0]["title"] == "MyVuln"
    assert "Android: `a.b.c`" in data[0]["location"]
    assert data[1]["id"] == 2
    assert data[1]["risk_rating"] == "High"
    assert data[1]["title"] == "OtherVuln"


def testVulnzDump_whenOptionsAreValid_csvOutputFileIsCreated(
    mocker: plugin.MockerFixture,
    tmpdir: _pytest._py.path.LocalPath,
    db_engine_path: str,
) -> None:
    """Test oxo vulnz dump command with correct commands and options.
    Should create a csv file with the vulnerabilities.

    tmpdir : pytest fixture for temporary paths & files.
    """

    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create(title="test")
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
        references=[{"title": "dummy title", "url": "https://dummy.co/path"}],
        location={
            "android_store": {"package_name": "a.b.c"},
            "metadata": [{"type": "CODE_LOCATION", "value": "dir/file.js:41"}],
        },
        scan_id=create_scan_db.id,
    )

    output_file = pathlib.Path(tmpdir) / "output.csv"

    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "dump",
            "-s",
            str(vuln_db.scan_id),
            "-o",
            str(output_file),
            "-f",
            "csv",
        ],
    )
    with output_file.open("r", encoding="utf-8") as file:
        csvreader = csv.reader(file)
        header = next(csvreader)
        data = []
        for row in csvreader:
            if row:
                data.append(row)

    assert result.exception is None
    assert "Vulnerabilities saved" in result.output
    assert header == [
        "id",
        "title",
        "location",
        "risk_rating",
        "cvss_v3_vector",
        "short_description",
        "description",
        "recommendation",
        "references",
        "technical_detail",
    ]
    assert data[0][3] == "High"
    assert "Android: `a.b.c`" in data[0][2]
    assert "dummy title: https://dummy.co/path" in data[0][-2]


def testVulnzDumpInOrderOfSeverity_whenOptionsAreValid_jsonOutputFileIsCreated(
    mocker: plugin.MockerFixture,
    tmpdir: _pytest._py.path.LocalPath,
    db_engine_path: str,
) -> None:
    """Test oxo vulnz dump command with correct commands and options.
    Should create a json file with the vulnerabilities, ordered by the risk severity.

    tmpdir : pytest fixture for temporary paths & files.
    """
    runner = CliRunner()
    mocker.patch.object(models, "ENGINE_URL", db_engine_path)
    create_scan_db = models.Scan.create(title="test")
    assert create_scan_db.id is not None

    vuln_db = models.Vulnerability.create(
        title="MyVuln",
        short_description="Xss",
        description="Javascript Vuln",
        recommendation="Sanitize data",
        technical_detail="a=$input",
        risk_rating="HARDENING",
        cvss_v3_vector="5:6:7",
        dna="121312",
        scan_id=create_scan_db.id,
        references=[],
    )

    output_file = pathlib.Path(tmpdir) / "output.jsonl"
    result = runner.invoke(
        rootcli.rootcli,
        [
            "vulnz",
            "dump",
            "-s",
            str(vuln_db.scan_id),
            "-o",
            str(output_file),
            "-f",
            "jsonl",
        ],
    )

    assert "Vulnerabilities saved" in result.output
    with open(output_file, "r", encoding="utf-8") as f:
        data = []
        for obj in f:
            data.append(json.loads(obj))
    assert "MyVuln" in data[0]["title"]
    assert data[0]["risk_rating"] == "Hardening"
    assert data[0]["id"] == 1
