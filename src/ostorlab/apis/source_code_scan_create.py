"""Create source code scan API.

The platform fetches the code itself through the source code integration of the organisation, so a scan
targets a repository reference instead of an uploaded file.
"""

import dataclasses
import json
from collections.abc import Sequence

from ostorlab.apis import request
from ostorlab.apis import scan_create

REPOSITORIES_PAGE_SIZE = 100


@dataclasses.dataclass(frozen=True)
class Repository:
    """Repository reachable through a source code integration of the organisation."""

    id: str
    full_name: str
    private: bool
    default_branch: str
    url: str
    provider: str


class RepositoriesAPIRequest(request.APIRequest):
    """Search one page of the repositories reachable through the source code integrations of the organisation.

    The search is a substring match, so a full name also matches its longer siblings (`acme/api` matches
    `acme/api-v2`) and the exact match can be on a later page. A page shorter than `REPOSITORIES_PAGE_SIZE` is
    the last one.
    """

    def __init__(self, search: str, page: int = 1) -> None:
        self._search = search
        self._page = page

    @property
    def query(self) -> str:
        """Defines the query to search the repositories.

        Returns:
            The query to search the repositories.
        """
        return """
query Repositories($page: Int, $numberElements: Int, $search: String) {
  repositories(page: $page, numberElements: $numberElements, search: $search) {
    repositories {
      id
      fullName
      private
      defaultBranch
      url
      provider
    }
  }
}
        """

    @property
    def data(self) -> dict[str, str]:
        """Sets the query and variables to search the repositories.

        Returns:
            The query and variables to search the repositories.
        """
        return {
            "query": self.query,
            "variables": json.dumps(
                {
                    "page": self._page,
                    "numberElements": REPOSITORIES_PAGE_SIZE,
                    "search": self._search,
                }
            ),
        }


class CreateSourceCodeScanAPIRequest(request.APIRequest):
    """Create a source code scan of a repository reachable through a source code integration."""

    def __init__(
        self,
        repository: Repository,
        scan_profile: str,
        title: str | None = None,
        commit_hash: str | None = None,
        branch_name: str | None = None,
        scan_source: scan_create.ScanSource | None = None,
        tokens: int | None = None,
        ai_provider_api_key_id: int | None = None,
        max_risk: int | None = None,
        excluded_file_paths: Sequence[str] = (),
        included_file_paths: Sequence[str] = (),
    ) -> None:
        self._repository = repository
        self._scan_profile = scan_profile
        self._title = title
        self._commit_hash = commit_hash
        self._branch_name = branch_name
        self._scan_source = scan_source
        self._tokens = tokens
        self._ai_provider_api_key_id = ai_provider_api_key_id
        self._max_risk = max_risk
        self._excluded_file_paths = excluded_file_paths
        self._included_file_paths = included_file_paths

    @property
    def query(self) -> str:
        """Defines the query to create a source code scan.

        Returns:
            The query to create a source code scan.
        """
        variable_definitions = [
            "$repository: RepositoryInputType!",
            "$scanProfile: String",
            "$title: String",
            "$commitHash: String",
            "$branchName: String",
        ]
        arguments = [
            "repository: $repository",
            "scanProfile: $scanProfile",
            "title: $title",
            "commitHash: $commitHash",
            "branchName: $branchName",
        ]
        if self._scan_source is not None:
            variable_definitions.append("$scanSource: ScanSourceInputType")
            arguments.append("scanSource: $scanSource")
        if self._tokens is not None:
            variable_definitions.append("$tokens: Int")
            arguments.append("tokens: $tokens")
        if self._ai_provider_api_key_id is not None:
            variable_definitions.append("$aiProviderApiKeys: AIKeyInputType")
            arguments.append("aiProviderApiKeys: $aiProviderApiKeys")
        if self._max_risk is not None:
            variable_definitions.append("$maxRisk: Int")
            arguments.append("maxRisk: $maxRisk")
        if len(self._excluded_file_paths) > 0:
            variable_definitions.append("$excludedFilePaths: [String!]")
            arguments.append("excludedFilePaths: $excludedFilePaths")
        if len(self._included_file_paths) > 0:
            variable_definitions.append("$includedFilePaths: [String!]")
            arguments.append("includedFilePaths: $includedFilePaths")
        return f"""
mutation SourceCodeScan({", ".join(variable_definitions)}) {{
  createSourceCodeScan({", ".join(arguments)}) {{
    scan {{
      id
    }}
  }}
}}
        """

    @property
    def data(self) -> dict[str, str]:
        """Sets the query and variables to create the source code scan.

        Returns:
            The query and variables to create the source code scan.
        """
        variables: dict[str, object] = {
            "repository": {
                "id": self._repository.id,
                "fullName": self._repository.full_name,
                "private": self._repository.private,
                "defaultBranch": self._repository.default_branch,
                "url": self._repository.url,
                "provider": self._repository.provider,
            },
            "scanProfile": self._scan_profile,
            "title": self._title,
            "commitHash": self._commit_hash,
            "branchName": self._branch_name,
        }
        if self._scan_source is not None:
            variables["scanSource"] = {
                "source": self._scan_source.source,
                "repository": self._scan_source.repository,
                "prNumber": self._scan_source.pr_number,
                "branch": self._scan_source.branch,
            }
        if self._tokens is not None:
            variables["tokens"] = self._tokens
        if self._ai_provider_api_key_id is not None:
            variables["aiProviderApiKeys"] = {
                "allAiProviderApiKeyId": self._ai_provider_api_key_id
            }
        if self._max_risk is not None:
            variables["maxRisk"] = self._max_risk
        if len(self._excluded_file_paths) > 0:
            variables["excludedFilePaths"] = list(self._excluded_file_paths)
        if len(self._included_file_paths) > 0:
            variables["includedFilePaths"] = list(self._included_file_paths)
        return {"query": self.query, "variables": json.dumps(variables)}
