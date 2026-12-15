"""Remote runtime runs on Ostorlab cloud.

The remote runtime provides capabilities identical to local runtime with extra features, like data persistence,
improved data visualization, automated scaling for improved performance, agent improved data warehouse for improved
detection and several other improvements.
"""

from __future__ import annotations

import builtins
import ipaddress
import json
import logging
import typing
from typing import Any

import click
import rich
from rich import markdown
from rich import panel

from ostorlab import configuration_manager
from ostorlab.apis import agent_details
from ostorlab.apis import agent_group
from ostorlab.apis import assets as api_assets
from ostorlab.apis import create_agent_scan
from ostorlab.apis import create_scan_from_agent_group_definition
from ostorlab.apis import scan_list
from ostorlab.apis import scan_stop
from ostorlab.apis import vulnz_describe
from ostorlab.apis import vulnz_list
from ostorlab.apis.runners import authenticated_runner
from ostorlab.apis.runners import runner
from ostorlab.assets import asset as base_asset
from ostorlab.assets import link
from ostorlab.cli import console as cli_console
from ostorlab.cli import dumpers
from ostorlab.runtimes import definitions
from ostorlab.runtimes import runtime
from ostorlab.runtimes.local.models import models
from ostorlab.utils import styles

logger = logging.getLogger(__name__)

AgentType = dict[str, Any]
console = cli_console.Console()

_SCAN_FROM_AGENT_GROUP_DEFINITION_UNKNOWN_ERRORS = (
    f'Cannot query field "{create_scan_from_agent_group_definition.MUTATION_NAME}"',
    f'Unknown type "{create_scan_from_agent_group_definition.SCAN_INPUT_TYPE}"',
)


class CloudRuntime(runtime.Runtime[int]):
    """Cloud runtime runs agents from Ostorlab Cloud."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        """cloud runtime instance running on Ostorlab cloud.
        cloud runtime communicates over a GraphQL API.
        """
        super().__init__()
        del args, kwargs

    def can_run(self, agent_group_definition: definitions.AgentGroupDefinition) -> bool:
        """Checks if the runtime is capable of running the provided agent run definition.

        Args:
            agent_group_definition: The agent group definition of a set of agents.

        Returns:
            True if can run, false otherwise.
        """
        try:
            config_manager = configuration_manager.ConfigurationManager()

            if not config_manager.is_authenticated:
                console.error(
                    "You need to be authenticated before using the cloud runtime."
                )
                return False

            do_agents_exist = self._check_agents_exist(agent_group_definition)
            return do_agents_exist
        except runner.ResponseError as error_msg:
            console.error(str(error_msg))
            return False

    def scan(
        self,
        title: typing.Optional[str],
        agent_group_definition: definitions.AgentGroupDefinition,
        assets: typing.Optional[typing.Sequence[base_asset.Asset]],
    ) -> None:
        """Triggers a scan using the provided agent group definition and asset target.

        Args:
            title: The title of the scan.
            agent_group_definition: The agent group definition of a set of agents.
            assets: The scan target asset.

        Returns:
            None
        """
        try:
            # Support multiple link assets for local runtime for the cloud runtime.
            scan_assets = typing.cast(typing.Sequence[base_asset.Asset], assets)
            asset: base_asset.Asset | builtins.list[link.Link]
            if all(isinstance(a, link.Link) for a in scan_assets) is True:
                asset = typing.cast(builtins.list[link.Link], assets)
            elif len(scan_assets) > 1:
                logger.warning(
                    "Assets has more than one, scan will only target first asset."
                )
                asset = scan_assets[0]
            else:
                asset = scan_assets[0]
            api_runner = authenticated_runner.AuthenticatedAPIRunner(
                endpoint=self.api_url
            )

            agents = self._agents_from_agent_group_def(
                api_runner, agent_group_definition
            )
            name = agent_group_definition.name
            description = agent_group_definition.description

            console.info("Creating asset")
            asset_id = self._create_asset(api_runner, asset)

            console.info("Creating scan")
            is_scan_created = self._create_scan_from_agent_group_definition(
                api_runner, asset_id, name, agents, title
            )
            if is_scan_created is False:
                console.info("Creating agent group")
                agent_group_id = self._create_agent_group(
                    api_runner, name, description, agents
                )
                self._create_scan(api_runner, asset_id, agent_group_id, title)

            console.success("Scan created successfully.")
        except runner.ResponseError as error_msg:
            console.error(str(error_msg))

    def stop(self, scan_id: int) -> None:
        """Stops a scan.

        Args:
            scan_id: The id of the scan to stop.
        """
        try:
            api_runner = authenticated_runner.AuthenticatedAPIRunner(
                endpoint=self.api_url
            )
            response = api_runner.execute(scan_stop.ScanStopAPIRequest(scan_id))
            if response.get("errors") is not None:
                console.error(f"Scan with id {scan_id} not found")
            else:
                console.success("Scan stopped successfully")
        except runner.Error:
            console.error("Could not stop scan.")

    def list(
        self,
        page: int = 1,
        number_elements: int = 10,
        state: typing.Optional[str] = None,
    ) -> typing.Optional[list[runtime.Scan]]:
        """Lists scans managed by runtime.

        Args:
            page: Page number for list pagination (default 1).
            number_elements: count of elements to show in the listed page (default 10).
            state: Filter scans by state.

        Returns:
            List of scan objects.
        """
        try:
            api_runner = authenticated_runner.AuthenticatedAPIRunner(
                endpoint=self.api_url
            )
            response = api_runner.execute(
                scan_list.ScansListAPIRequest(page, number_elements, state)
            )
            scans = response["data"]["scans"]["scans"]

            return [
                runtime.Scan(
                    id=scan["id"],
                    asset=scan["assetType"],
                    created_time=scan["createdTime"],
                    progress=scan["progress"],
                    risk_rating=scan["riskRating"],
                )
                for scan in scans
            ]

        except runner.Error:
            console.error("Could not fetch scans.")
            return None

    def install(self) -> None:
        """No installation action.

        Returns:
            None
        """

    def _prepare_vuln_location_markdown(
        self, location: typing.Optional[dict[str, Any]]
    ) -> str:
        """Returns a markdown display of the exact target where the vulnerability was found."""
        location = location or {}
        asset_data = location.get("asset")
        if location is None or asset_data is None:
            return ""
        location_markdwon_value = ""
        if asset_data.get("name") is not None:
            domain_name = asset_data.get("name")
            location_markdwon_value = f"Domain: {domain_name}  \n"
        elif (
            asset_data.get("host") is not None
            and self._is_ipv4(asset_data.get("host")) is True
        ):
            host = asset_data.get("host")
            location_markdwon_value = f"IPv4: {host}  \n"
        elif (
            asset_data.get("host") is not None
            and self._is_ipv6(asset_data.get("host")) is True
        ):
            host = asset_data.get("host")
            location_markdwon_value = f"IPv6: {host}  \n"
        elif asset_data.get("packageName") is not None:
            package_name = asset_data.get("packageName")
            location_markdwon_value = f"Android package name: {package_name}  \n"
        elif asset_data.get("bundleId") is not None:
            bundle_id = asset_data.get("bundleId")
            location_markdwon_value = f"iOS bundle id: {bundle_id}  \n"
        elif asset_data.get("bundleName") is not None:
            bundle_name = asset_data.get("bundleName")
            location_markdwon_value = f"HarmonyOS bundle name: {bundle_name}  \n"
        elif asset_data.get("repositoryUrl") is not None:
            repository_url = asset_data.get("repositoryUrl")
            location_markdwon_value = f"Repository: {repository_url}  \n"
        elif asset_data.get("nodeKey") is not None:
            node_type = asset_data.get("nodeType")
            node_key = asset_data.get("nodeKey")
            location_markdwon_value = f"Node {node_type}: {node_key}  \n"
        else:
            raise ValueError(f"Unknown asset : {asset_data}")

        for metadata in location.get("metadata", []):
            metad_type = metadata.get("metadataType")
            metad_value = (metadata.get("metadataValue") or {}).get("value")
            if metad_value is None:
                continue
            location_markdwon_value += f"{metad_type}: {metad_value}  \n"

        return location_markdwon_value

    def _is_ipv4(self, ip: str) -> bool:
        """Check if the provided IP is an IPv4 address.

        Args:
            ip: The IP address to check.

        Returns:
            True if the IP is an IPv4 address, False otherwise.
        """
        try:
            ipaddress.IPv4Address(ip)
            return True
        except ipaddress.AddressValueError:
            return False

    def _is_ipv6(self, ip: str) -> bool:
        """Check if the provided IP is an IPv6 address.

        Args:
            ip: The IP address to check.

        Returns:
            True if the IP is an IPv6 address, False otherwise.
        """
        try:
            ipaddress.IPv6Address(ip)
            return True
        except ipaddress.AddressValueError:
            return False

    def list_vulnz(
        self,
        scan_id: int,
        page: int = 1,
        number_elements: int = 10,
        filter_risk_rating: typing.Optional[builtins.list[str]] = None,
        search: typing.Optional[str] = None,
        order_by: typing.Optional[str] = None,
    ) -> None:
        """List vulnz from the cloud using and render them in a table.

        Args:
            scan_id: scan id to list vulnz from.
            page: optional page number.
            number_elements: optional number of elements per page.
            filter_risk_rating: optional risk rating to filter vulnz by.
            search: optional search string to filter vulnz by.
        """
        try:
            api_runner = authenticated_runner.AuthenticatedAPIRunner(
                endpoint=self.api_url
            )
            response = api_runner.execute(
                vulnz_list.VulnzListAPIRequest(
                    scan_id=scan_id,
                    number_elements=number_elements,
                    page=page,
                )
            )
            vulnerabilities = response["data"]["scan"]["vulnerabilities"][
                "vulnerabilities"
            ]
            vulnz_list_table = []

            if filter_risk_rating is not None:
                filter_risk_rating = [risk.upper() for risk in filter_risk_rating]
                vulz_risk_rating = [
                    vuln
                    for vuln in vulnerabilities
                    if vuln["detail"]["riskRating"].upper() in filter_risk_rating
                ]
                vulnerabilities = vulz_risk_rating

            if search is not None:
                search = search.lower()
                vulz_search = [
                    vuln
                    for vuln in vulnerabilities
                    if search in vuln["detail"]["title"].lower()
                    or search in vuln["detail"]["shortDescription"].lower()
                    or search in vuln["detail"]["description"].lower()
                    or search in vuln["detail"]["recommendation"].lower()
                    or search in vuln["technicalDetail"].lower()
                ]
                vulnerabilities = vulz_search

            for vulnerability in vulnerabilities:
                vulnerability_location_markdown = self._prepare_vuln_location_markdown(
                    vulnerability.get("vulnerabilityLocation")
                )
                vulnz_list_table.append(
                    {
                        "id": str(vulnerability["id"]),
                        "risk_rating": styles.style_risk(
                            vulnerability["detail"]["riskRating"].upper()
                        ),
                        "cvss_v3_vector": vulnerability["detail"]["cvssV3Vector"],
                        "title": vulnerability["detail"]["title"],
                        "short_description": markdown.Markdown(
                            vulnerability["detail"]["shortDescription"]
                        ),
                        "location": markdown.Markdown(vulnerability_location_markdown),
                    }
                )

            columns = {
                "Id": "id",
                "Title": "title",
                "Vulnerable target": "location",
                "Risk Rating": "risk_rating",
                "CVSS V3 Vector": "cvss_v3_vector",
                "Short Description": "short_description",
            }
            title = f"Scan {scan_id}: Found {len(vulnz_list_table)} vulnerabilities."
            console.table(columns=columns, data=vulnz_list_table, title=title)
            has_next_page: bool = response["data"]["scan"]["vulnerabilities"][
                "pageInfo"
            ]["hasNext"]
            num_pages = response["data"]["scan"]["vulnerabilities"]["pageInfo"][
                "numPages"
            ]
            if has_next_page is True:
                console.info("Fetch next page?")
                page = page + 1
                if click.confirm(f"page {page + 1} of {num_pages}"):
                    self.list_vulnz(
                        scan_id=scan_id,
                        page=page,
                        number_elements=number_elements,
                        filter_risk_rating=filter_risk_rating,
                        search=search,
                    )
        except runner.Error:
            console.error(f"scan with id {scan_id} does not exist.")

    def _prepare_references_markdown(
        self, references: builtins.list[dict[str, str]]
    ) -> typing.Optional[str]:
        """Returns a markdown display of the references of a vulnerability."""
        if references is None or len(references) == 0:
            return None

        references_markdwon_value = ""
        for reference in references:
            title = reference.get("title", "")
            url = reference.get("url", "")
            reference_markdwon = f"{title}: {url}  \n"
            references_markdwon_value += reference_markdwon

        return references_markdwon_value

    def _print_vulnerability(
        self, vulnerability: typing.Optional[dict[str, Any]]
    ) -> None:
        """Print vulnerability details"""
        if vulnerability is None:
            return
        vulnerability_location_markdown = self._prepare_vuln_location_markdown(
            vulnerability.get("vulnerabilityLocation")
        )
        vulnz_list_data = [
            {
                "id": str(vulnerability["id"]),
                "risk_rating": styles.style_risk(
                    vulnerability["customRiskRating"].upper()
                ),
                "cvss_v3_vector": vulnerability["detail"]["cvssV3Vector"],
                "title": vulnerability["detail"]["title"],
                "short_description": markdown.Markdown(
                    vulnerability["detail"]["shortDescription"]
                ),
                "location": vulnerability_location_markdown,
            }
        ]
        columns = {
            "Id": "id",
            "Title": "title",
            "Vulnerable target": "location",
            "Risk Rating": "risk_rating",
            "CVSSv3 Vector": "cvss_v3_vector",
            "Short Description": "short_description",
        }
        title = f"Describing vulnerability {vulnerability['id']}"
        console.table(columns=columns, data=vulnz_list_data, title=title)
        rich.print(
            panel.Panel(
                markdown.Markdown(vulnerability["detail"]["description"]),
                title="Description",
            )
        )
        rich.print(
            panel.Panel(
                markdown.Markdown(vulnerability["detail"]["recommendation"]),
                title="Recommendation",
            )
        )
        references_markdown_value = self._prepare_references_markdown(
            vulnerability["detail"].get("references", [])
        )
        if references_markdown_value is not None:
            rich.print(
                panel.Panel(
                    markdown.Markdown(references_markdown_value), title="references"
                )
            )
        rich.print(
            panel.Panel(
                markdown.Markdown(vulnerability["technicalDetail"]),
                title="Technical details",
            )
        )
        if vulnerability.get("exploitationDetail") is not None:
            rich.print(
                panel.Panel(
                    markdown.Markdown(
                        typing.cast(str, vulnerability.get("exploitationDetail"))
                    ),
                    title="Exploitation details",
                )
            )

    def describe_vuln(
        self,
        scan_id: int,
        vuln_id: typing.Optional[int],
        page: int = 1,
        number_elements: int = 10,
    ) -> None:
        """Fetch and show the full details of specific vuln from the cloud, or all the vulnz for a specific scan.

        Args:
            scan_id: scan id to show all vulnerabilities.
            vuln_id: optional vuln id to describe.
            page: page number.
            number_elements: number of items to show per page.
        """
        try:
            api_runner = authenticated_runner.AuthenticatedAPIRunner(
                endpoint=self.api_url
            )
            if scan_id is not None:
                response = api_runner.execute(
                    vulnz_describe.ScanVulnzDescribeAPIRequest(
                        scan_id=scan_id,
                        vuln_id=vuln_id,
                        page=page,
                        number_elements=number_elements,
                    )
                )
                vulnerabilities = response["data"]["scan"]["vulnerabilities"][
                    "vulnerabilities"
                ]
                for v in vulnerabilities:
                    self._print_vulnerability(v)
                num_pages = response["data"]["scan"]["vulnerabilities"]["pageInfo"][
                    "numPages"
                ]
                console.success(
                    f"Vulnerabilities listed successfully. page {page} of {num_pages} pages"
                )
                has_next_page: bool = response["data"]["scan"]["vulnerabilities"][
                    "pageInfo"
                ]["hasNext"]
                if has_next_page is True:
                    console.info("Fetch next page?")
                    page = page + 1
                    if click.confirm(f"page {page + 1} of {num_pages}"):
                        self.describe_vuln(
                            scan_id=scan_id,
                            vuln_id=vuln_id,
                            page=page,
                            number_elements=number_elements,
                        )

        except runner.ResponseError:
            console.error("Vulnerability / scan not Found.")

    def _fetch_scan_vulnz(
        self, scan_id: int, page: int = 1, number_elements: int = 10
    ) -> dict[str, Any]:
        api_runner = authenticated_runner.AuthenticatedAPIRunner(endpoint=self.api_url)
        return api_runner.execute(
            vulnz_list.VulnzListAPIRequest(
                scan_id=scan_id, number_elements=number_elements, page=page
            )
        )

    def dump_vulnz(
        self,
        scan_id: int,
        dumper: dumpers.VulnzDumper,
        page: int = 1,
        number_elements: int = 10,
    ) -> None:
        """fetch vulnz from the cloud runtime.
        fetching all vulnz for a specific scan and saving in a specific format, in order to fetch all vulnerabilities
        {number_elements|10} for each request, this function run in an infinity loop (recursive)
        Args:
            dumper: VulnzDumper class
            scan_id: scan id to dump vulnz from.
            page: page number
            number_elements: number of elements per reach page
        """
        has_next_page = True
        with console.status(f"fetching vulnerabilities for scan scan-id={scan_id}"):
            while has_next_page:
                response = self._fetch_scan_vulnz(
                    scan_id, page=page, number_elements=number_elements
                )
                has_next_page = (
                    response["data"]["scan"]["vulnerabilities"]["pageInfo"]["hasNext"]
                    | False
                )
                page = page + 1
                vulnerabilities = response["data"]["scan"]["vulnerabilities"][
                    "vulnerabilities"
                ]
                vulnz_list_table = []
                for vulnerability in vulnerabilities:
                    references_markdown = self._prepare_references_markdown(
                        vulnerability["detail"].get("references", [])
                    )
                    vulnerability_location_markdown = (
                        self._prepare_vuln_location_markdown(
                            vulnerability.get("vulnerabilityLocation")
                        )
                    )
                    vuln = {
                        "id": str(vulnerability["id"]),
                        "risk_rating": vulnerability["detail"]["riskRating"],
                        "cvss_v3_vector": vulnerability["detail"]["cvssV3Vector"],
                        "title": vulnerability["detail"]["title"],
                        "short_description": vulnerability["detail"][
                            "shortDescription"
                        ],
                        "description": vulnerability["detail"]["description"],
                        "recommendation": vulnerability["detail"]["recommendation"],
                        "references": references_markdown,
                        "technical_detail": vulnerability["technicalDetail"],
                        "location": vulnerability_location_markdown,
                    }
                    vulnz_list_table.append(vuln)
                dumper.dump(vulnz_list_table)
                console.success(
                    f"{len(vulnerabilities)} Vulnerabilities saved to {dumper.output_path}"
                )

    def _check_agents_exist(
        self, agent_group_definition: definitions.AgentGroupDefinition
    ) -> bool:
        """Send API requests to check if agents exist."""
        api_runner = authenticated_runner.AuthenticatedAPIRunner(endpoint=self.api_url)

        for agent in agent_group_definition.agents:
            response = api_runner.execute(
                agent_details.AgentDetailsAPIRequest(agent.key)
            )
            if response.get("errors") is not None:
                console.error(f"The agent {agent.key} does not exist")
                return False
        return True

    def _to_serialized(self, value: Any) -> typing.Optional[bytes | memoryview[int]]:
        if isinstance(value, (bytes, memoryview)):
            return value
        elif isinstance(value, (list, bool)):
            try:
                return json.dumps(value).encode()
            except TypeError as e:
                raise ValueError(f"type {value} is not JSON serializable") from e
        elif isinstance(value, (int, float)):
            return str(value).encode()
        elif isinstance(value, str):
            return value.encode()
        return None

    def _agents_from_agent_group_def(
        self,
        api_runner: runner.APIRunner,
        agent_group_definition: definitions.AgentGroupDefinition,
    ) -> builtins.list[AgentType]:
        """Creates list of agents dicts from an agent group definition."""
        agents = []
        for agent_def in agent_group_definition.agents:
            agent_detail = api_runner.execute(
                agent_details.AgentDetailsAPIRequest(agent_def.key)
            )
            agent_version = agent_detail["data"]["agent"]["versions"]["versions"][0][
                "version"
            ]
            agent: AgentType = {}
            agent["agentKey"] = agent_def.key
            agent["version"] = agent_version

            agent_args = []
            for arg in agent_def.args:
                agent_args.append(
                    {
                        "name": arg.name,
                        "type": arg.type,
                        "value": self._to_serialized(arg.value),
                    }
                )
            agent["args"] = agent_args
            agents.append(agent)
        return agents

    def _create_agent_group(
        self,
        api_runner: authenticated_runner.AuthenticatedAPIRunner,
        name: typing.Optional[str],
        description: typing.Optional[str],
        agents: builtins.list[AgentType],
    ) -> int | str:
        """Sends an API request to create an agent group.

        Returns:
            id opf the created agent group.
        """
        request = agent_group.CreateAgentGroupAPIRequest(name, description, agents)
        response = api_runner.execute_ubjson_request(request)
        agent_group_id = response["data"]["publishAgentGroup"]["agentGroup"]["id"]
        return typing.cast(int | str, agent_group_id)

    def _create_asset(
        self,
        api_runner: runner.APIRunner,
        asset: base_asset.Asset | builtins.list[link.Link],
    ) -> int | str:
        """Sends an API request to create an asset.

        Returns:
            id of the created asset.
        """
        request = api_assets.CreateAssetAPIRequest(asset)
        response = api_runner.execute(request)
        asset_id = response["data"]["createAsset"]["asset"]["id"]
        return typing.cast(int | str, asset_id)

    def _create_scan_from_agent_group_definition(
        self,
        api_runner: authenticated_runner.AuthenticatedAPIRunner,
        asset_id: int | str,
        name: typing.Optional[str],
        agents: builtins.list[AgentType],
        title: typing.Optional[str],
    ) -> bool:
        """Sends an API request to create a scan that runs the agents of the agent group definition.

        Returns:
            True once the scan is created, False when the API does not offer this request yet.
        """
        request = create_scan_from_agent_group_definition.CreateScanFromAgentGroupDefinitionAPIRequest(
            title, asset_id, name, agents
        )
        try:
            api_runner.execute_ubjson_request(request)
        except runner.ResponseError as error:
            if any(
                unknown_error in str(error)
                for unknown_error in _SCAN_FROM_AGENT_GROUP_DEFINITION_UNKNOWN_ERRORS
            ):
                logger.debug(
                    "The API cannot create a scan from an agent group definition: %s",
                    error,
                )
                return False
            raise
        return True

    def _create_scan(
        self,
        api_runner: runner.APIRunner,
        asset_id: int | str,
        agent_group_id: int | str,
        title: typing.Optional[str],
    ) -> None:
        """Sends an API request to create a scan."""
        request = create_agent_scan.CreateAgentScanAPIRequest(
            title, asset_id, agent_group_id
        )
        _ = api_runner.execute(request)

    def link_agent_group_scan(
        self,
        scan: models.Scan,
        agent_group_definition: definitions.AgentGroupDefinition,
    ) -> None:
        """Link the agent group to the scan in the database.

        Args:
            scan: The scan object.
            agent_group_definition: The agent group definition.
        """

    def link_assets_scan(
        self, scan_id: int, assets: typing.Optional[builtins.list[base_asset.Asset]]
    ) -> None:
        """Link the assets to the scan in the database.

        Args:
            scan_id: The scan id.
            assets: The list of assets.
        """
