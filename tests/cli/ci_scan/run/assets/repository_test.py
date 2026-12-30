"""Tests for the repository asset of the ci-scan run command."""

import json
import multiprocessing
import re
from typing import Any

import pytest
from click import testing as click_testing
from pytest_mock import plugin

from ostorlab.apis import source_code_scan_create
from ostorlab.apis.runners import runner as base_runner
from ostorlab.cli import rootcli

EXECUTE_PATH = (
    "ostorlab.apis.runners.authenticated_runner.AuthenticatedAPIRunner.execute"
)
REPOSITORY = {
    "id": "1380473625",
    "fullName": "acme/demo",
    "private": True,
    "defaultBranch": "main",
    "url": "https://github.com/acme/demo",
    "provider": "GITHUB",
}
SCAN_CREATED = {"data": {"createSourceCodeScan": {"scan": {"id": "7"}}}}


def _repositories_result(*repositories: dict[str, Any]) -> dict[str, Any]:
    return {"data": {"repositories": {"repositories": list(repositories)}}}


def _scan_info_result(progress: str, risk_rating: str | None) -> dict[str, Any]:
    return {"data": {"scan": {"progress": progress, "riskRating": risk_rating}}}


def _normalize_output(text: str) -> str:
    """Strip ANSI escape sequences and the line wrapping of the console."""
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _invoke(*args: str) -> click_testing.Result:
    return click_testing.CliRunner().invoke(
        rootcli.rootcli, ["--api-key=12", "ci-scan", "run", *args]
    )


def testRepositoryScan_whenCommitProvided_shouldCreateScanOfResolvedRepository(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=Acme/Demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    assert "Scan created with id 7." in _normalize_output(result.output)
    search_variables = json.loads(execute.call_args_list[0].args[0].data["variables"])
    assert search_variables["search"] == "Acme/Demo"
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["repository"] == REPOSITORY
    assert create_variables["commitHash"] == "0123abcd"
    assert create_variables["branchName"] is None
    assert create_variables["scanProfile"] == "Source Code Fast Scan"
    assert create_variables["title"] == "CI scan"


def testRepositoryScan_whenIacProfile_shouldCreateInfrastructureAsCodeScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=iac_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["scanProfile"] == "Infrastructure as Code Scan"
    assert create_variables["commitHash"] == "0123abcd"


def testRepositoryScan_whenSourceProvided_shouldSendScanSource(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "--source=github",
        "--repository=acme/demo",
        "--pr-number=11",
        "--branch=dev",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["scanSource"] == {
        "source": "github",
        "repository": "acme/demo",
        "prNumber": "11",
        "branch": "dev",
    }
    assert create_variables["commitHash"] == "0123abcd"


def testRepositoryScan_whenSourceOmitted_shouldNotSendScanSource(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert "scanSource" not in create_variables


def testRepositoryScan_whenRepositoryNotReachable_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH, side_effect=[_repositories_result()])

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--branch=main",
    )

    assert result.exit_code == 2
    assert (
        "Expected one repository named acme/demo in the source code integrations of the organisation, found 0."
        in _normalize_output(result.output)
    )
    assert execute.call_count == 1


def testRepositoryScan_whenNameMatchesSeveralRepositories_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    gitlab_repository = {**REPOSITORY, "id": "42", "provider": "GITLAB"}
    execute = mocker.patch(
        EXECUTE_PATH,
        side_effect=[_repositories_result(REPOSITORY, gitlab_repository)],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--branch=main",
    )

    assert result.exit_code == 2
    assert "found 2." in _normalize_output(result.output)
    assert execute.call_count == 1


def testRepositoryScan_whenRepositoryListedByTwoIntegrations_shouldCreateScanOnce(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH,
        side_effect=[_repositories_result(REPOSITORY, dict(REPOSITORY)), SCAN_CREATED],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    assert execute.call_count == 2
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["repository"] == REPOSITORY


def testRepositoryScan_whenRepositoryIsPastFirstSearchPage_shouldCreateScanOfIt(
    mocker: plugin.MockerFixture,
) -> None:
    similar_repositories = [
        {**REPOSITORY, "id": str(index), "fullName": f"acme/demo-{index}"}
        for index in range(source_code_scan_create.REPOSITORIES_PAGE_SIZE)
    ]
    execute = mocker.patch(
        EXECUTE_PATH,
        side_effect=[
            _repositories_result(*similar_repositories),
            _repositories_result(REPOSITORY),
            SCAN_CREATED,
        ],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    second_search_variables = json.loads(
        execute.call_args_list[1].args[0].data["variables"]
    )
    assert second_search_variables["page"] == 2
    create_variables = json.loads(execute.call_args_list[2].args[0].data["variables"])
    assert create_variables["repository"] == REPOSITORY


def testRepositoryScan_whenCommitAndBranchBothProvided_shouldExitWithError(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
        "--branch=main",
    )

    assert result.exit_code == 2
    assert "Set exactly one of --commit or --branch." in _normalize_output(
        result.output
    )
    assert execute.call_count == 0


def testRepositoryScan_whenRiskRatingAboveThreshold_shouldExitWithError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("time.sleep")
    scan_info = _scan_info_result("done", "high")
    mocker.patch(
        EXECUTE_PATH,
        side_effect=[
            _repositories_result(REPOSITORY),
            SCAN_CREATED,
            scan_info,
            scan_info,
        ],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "--break-on-risk-rating=medium",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "The scan risk rating is high." in _normalize_output(result.output)


def testRepositoryScan_whenScanErrors_shouldExitWithErrorStatus(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch("time.sleep")
    scan_info = _scan_info_result("error", None)
    mocker.patch(
        EXECUTE_PATH,
        side_effect=[
            _repositories_result(REPOSITORY),
            SCAN_CREATED,
            scan_info,
            scan_info,
        ],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "--break-on-risk-rating=high",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "The scan ended with status error before completing." in _normalize_output(
        result.output
    )


def testRepositoryScan_whenBranchProvided_shouldCreateScanOfBranch(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--branch=release",
    )

    assert result.exit_code == 0, result.output
    assert "Scan created with id 7." in _normalize_output(result.output)
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["branchName"] == "release"
    assert create_variables["commitHash"] is None


def testRepositoryScan_whenScanCreationRejected_shouldExitWithError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        EXECUTE_PATH,
        side_effect=[
            _repositories_result(REPOSITORY),
            base_runner.ResponseError("Repository is archived."),
        ],
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "Could not start the scan. Repository is archived." in _normalize_output(
        result.output
    )


def testRepositoryScan_whenScanStillRunningAfterMaxWait_shouldExitWithError(
    mocker: plugin.MockerFixture,
) -> None:
    mocker.patch(
        EXECUTE_PATH,
        side_effect=[
            _repositories_result(REPOSITORY),
            SCAN_CREATED,
            _scan_info_result("in_progress", None),
        ],
    )
    process_mock = mocker.patch.object(multiprocessing, "Process")
    process_mock.return_value.is_alive.return_value = True

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "--break-on-risk-rating=medium",
        "--max-wait-minutes=1",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "The scan is still running." in _normalize_output(result.output)


def testRepositoryScan_whenDeepProfileWithTokens_shouldCreateScanPaidWithTokens(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--tokens=500",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["scanProfile"] == "Source Code Deep Agentic Scan"
    assert create_variables["tokens"] == 500
    assert "aiProviderApiKeys" not in create_variables
    assert "maxRisk" not in create_variables


def testRepositoryScan_whenDeepProfileWithAiProviderKey_shouldCreateScanWithKeyAndMaxRisk(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--ai-provider-api-key-id=42",
        "--max-risk=10",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables["scanProfile"] == "Source Code Deep Agentic Scan"
    assert create_variables["aiProviderApiKeys"] == {"allAiProviderApiKeyId": 42}
    assert create_variables["maxRisk"] == 10
    assert "tokens" not in create_variables


def testRepositoryScan_whenDeepProfileWithoutPaymentOption_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert (
        "A deep source code scan requires --tokens, or --ai-provider-api-key-id with --max-risk."
        in _normalize_output(result.output)
    )
    assert execute.call_count == 0


def testRepositoryScan_whenDeepProfileWithTokensAndAiProviderKey_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--tokens=500",
        "--ai-provider-api-key-id=42",
        "--max-risk=10",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert (
        "Choose either --tokens or --ai-provider-api-key-id with --max-risk, not both."
        in _normalize_output(result.output)
    )
    assert execute.call_count == 0


def testRepositoryScan_whenDeepProfileHasAiProviderKeyWithoutMaxRisk_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--ai-provider-api-key-id=42",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "--max-risk is required with --ai-provider-api-key-id." in _normalize_output(
        result.output
    )
    assert execute.call_count == 0


def testRepositoryScan_whenDeepProfileHasTokensAndMaxRisk_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        "--tokens=500",
        "--max-risk=10",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert "--max-risk can only be used with --ai-provider-api-key-id." in (
        _normalize_output(result.output)
    )
    assert execute.call_count == 0


@pytest.mark.parametrize(
    ("extra_args", "expected_message"),
    [
        (("--tokens=0",), "--tokens must be a positive integer."),
        (
            ("--ai-provider-api-key-id=0", "--max-risk=10"),
            "--ai-provider-api-key-id must be a positive integer.",
        ),
        (
            ("--ai-provider-api-key-id=42", "--max-risk=0"),
            "--max-risk must be a positive integer.",
        ),
        (
            ("--max-risk=10",),
            "A deep source code scan requires --tokens, or --ai-provider-api-key-id with --max-risk.",
        ),
    ],
)
def testRepositoryScan_whenDeepProfileHasInvalidPaymentOptions_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
    extra_args: tuple[str, ...],
    expected_message: str,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_deep_scan",
        *extra_args,
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert expected_message in _normalize_output(result.output)
    assert execute.call_count == 0


def testRepositoryScan_whenNonDeepProfileHasPaymentOption_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--tokens=500",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 2
    assert (
        "The --tokens, --ai-provider-api-key-id and --max-risk options are only supported with --scan-profile=source_code_deep_scan."
        in _normalize_output(result.output)
    )
    assert execute.call_count == 0


@pytest.mark.parametrize(
    ("option", "variable"),
    [
        ("--excluded-file", "excludedFilePaths"),
        ("--included-file", "includedFilePaths"),
    ],
)
def testRepositoryScan_whenFileFilterProvided_shouldSendFilePaths(
    mocker: plugin.MockerFixture, option: str, variable: str
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
        f"{option}=tests/**",
        f"{option}=docs/my file.py",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert create_variables[variable] == ["tests/**", "docs/my file.py"]


def testRepositoryScan_whenExcludedAndIncludedFilesBothProvided_shouldExitWithoutCreatingScan(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(EXECUTE_PATH)

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
        "--excluded-file=tests/**",
        "--included-file=src/**",
    )

    assert result.exit_code == 2
    assert (
        "Choose either --excluded-file or --included-file, not both."
        in _normalize_output(result.output)
    )
    assert execute.call_count == 0


def testRepositoryScan_whenFileFiltersOmitted_shouldNotSendFilePaths(
    mocker: plugin.MockerFixture,
) -> None:
    execute = mocker.patch(
        EXECUTE_PATH, side_effect=[_repositories_result(REPOSITORY), SCAN_CREATED]
    )

    result = _invoke(
        "--scan-profile=source_code_fast_scan",
        "--title=CI scan",
        "repository",
        "--full-name=acme/demo",
        "--commit=0123abcd",
    )

    assert result.exit_code == 0, result.output
    create_variables = json.loads(execute.call_args_list[1].args[0].data["variables"])
    assert "excludedFilePaths" not in create_variables
    assert "includedFilePaths" not in create_variables
