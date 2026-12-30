"""Unittests for the source code scan create API requests."""

import json

from ostorlab.apis import scan_create
from ostorlab.apis import source_code_scan_create

REPOSITORY = source_code_scan_create.Repository(
    id="1380473625",
    full_name="acme/demo",
    private=True,
    default_branch="main",
    url="https://github.com/acme/demo",
    provider="GITHUB",
)


def testRepositoriesAPIRequest_whenSearchProvided_shouldSendSearchAndPageSize() -> None:
    api_request = source_code_scan_create.RepositoriesAPIRequest(search="acme/demo")

    data = api_request.data

    assert "repositories(page: $page" in data["query"]
    assert json.loads(data["variables"]) == {
        "page": 1,
        "numberElements": source_code_scan_create.REPOSITORIES_PAGE_SIZE,
        "search": "acme/demo",
    }


def testRepositoriesAPIRequest_whenPageProvided_shouldSendPage() -> None:
    api_request = source_code_scan_create.RepositoriesAPIRequest(
        search="acme/demo", page=3
    )

    data = api_request.data

    assert json.loads(data["variables"])["page"] == 3


def testCreateSourceCodeScanAPIRequest_whenCommitProvided_shouldSendRepositoryAndCommit() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        title="CI scan",
        commit_hash="0123abcd",
    )

    data = api_request.data

    assert "createSourceCodeScan(repository: $repository" in data["query"]
    assert json.loads(data["variables"]) == {
        "repository": {
            "id": "1380473625",
            "fullName": "acme/demo",
            "private": True,
            "defaultBranch": "main",
            "url": "https://github.com/acme/demo",
            "provider": "GITHUB",
        },
        "scanProfile": "Source Code Fast Scan",
        "title": "CI scan",
        "commitHash": "0123abcd",
        "branchName": None,
    }


def testCreateSourceCodeScanAPIRequest_whenBranchProvided_shouldSendBranchWithoutCommit() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        branch_name="main",
    )

    variables = json.loads(api_request.data["variables"])

    assert variables["branchName"] == "main"
    assert variables["commitHash"] is None


def testCreateSourceCodeScanAPIRequest_whenScanSourceProvided_shouldSendScanSource() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        commit_hash="0123abcd",
        scan_source=scan_create.ScanSource(
            source="github", repository="acme/demo", pr_number="11", branch="dev"
        ),
    )

    data = api_request.data

    assert "scanSource: $scanSource" in data["query"]
    assert json.loads(data["variables"])["scanSource"] == {
        "source": "github",
        "repository": "acme/demo",
        "prNumber": "11",
        "branch": "dev",
    }


def testCreateSourceCodeScanAPIRequest_whenScanSourceOmitted_shouldNotSendScanSource() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        commit_hash="0123abcd",
    )

    data = api_request.data

    assert "scanSource" not in data["query"]
    assert "scanSource" not in json.loads(data["variables"])


def testCreateSourceCodeScanAPIRequest_whenTokensProvided_shouldSendTokens() -> None:
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Deep Agentic Scan",
        commit_hash="0123abcd",
        tokens=500,
    )

    data = api_request.data
    variables = json.loads(data["variables"])

    assert "tokens: $tokens" in data["query"]
    assert "aiProviderApiKeys" not in data["query"]
    assert "maxRisk" not in data["query"]
    assert variables["tokens"] == 500
    assert "aiProviderApiKeys" not in variables
    assert "maxRisk" not in variables


def testCreateSourceCodeScanAPIRequest_whenAiProviderApiKeyProvided_shouldSendKeyAndMaxRisk() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Deep Agentic Scan",
        commit_hash="0123abcd",
        ai_provider_api_key_id=42,
        max_risk=10,
    )

    data = api_request.data
    variables = json.loads(data["variables"])

    assert "aiProviderApiKeys: $aiProviderApiKeys" in data["query"]
    assert "maxRisk: $maxRisk" in data["query"]
    assert "tokens" not in data["query"]
    assert variables["aiProviderApiKeys"] == {"allAiProviderApiKeyId": 42}
    assert variables["maxRisk"] == 10
    assert "tokens" not in variables


def testCreateSourceCodeScanAPIRequest_whenFileFiltersProvided_shouldSendFilePaths() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        commit_hash="0123abcd",
        excluded_file_paths=("tests/**", "src/app.py"),
        included_file_paths=("src/**",),
    )

    data = api_request.data
    variables = json.loads(data["variables"])

    assert "$excludedFilePaths: [String!]" in data["query"]
    assert "excludedFilePaths: $excludedFilePaths" in data["query"]
    assert "$includedFilePaths: [String!]" in data["query"]
    assert "includedFilePaths: $includedFilePaths" in data["query"]
    assert variables["excludedFilePaths"] == ["tests/**", "src/app.py"]
    assert variables["includedFilePaths"] == ["src/**"]


def testCreateSourceCodeScanAPIRequest_whenFileFiltersOmitted_shouldNotSendFilePaths() -> (
    None
):
    api_request = source_code_scan_create.CreateSourceCodeScanAPIRequest(
        repository=REPOSITORY,
        scan_profile="Source Code Fast Scan",
        commit_hash="0123abcd",
    )

    data = api_request.data
    variables = json.loads(data["variables"])

    assert "FilePaths" not in data["query"]
    assert "excludedFilePaths" not in variables
    assert "includedFilePaths" not in variables
