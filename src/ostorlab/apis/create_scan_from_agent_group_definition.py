"""Create a scan that runs an agent group definition via an API Request."""

from typing import Any
from typing import Optional

from ostorlab.apis import request

AgentType = dict[str, Any]

MUTATION_NAME = "createScanFromAgentGroupDefinition"
SCAN_INPUT_TYPE = "AgentGroupDefinitionScanInputType"


class CreateScanFromAgentGroupDefinitionAPIRequest(request.APIRequest):
    """Create a scan of an asset that runs the agents of an agent group definition."""

    def __init__(
        self,
        title: Optional[str],
        asset_id: int | str,
        agent_group_name: Optional[str],
        agents: list[AgentType],
    ) -> None:
        """Initializer"""
        self._title = title
        self._asset_id = asset_id
        self._agent_group_name = agent_group_name
        self._agents = agents

    @property
    def query(self) -> str | None:
        """Sets the query of the API request.

        Returns:
            The query to create the scan.
        """
        return f"""
            mutation CreateScanFromAgentGroupDefinition($scan: {SCAN_INPUT_TYPE}!){{
                {MUTATION_NAME}(scan: $scan) {{
                    scan{{
                        id
                    }}
                }}
            }}
        """

    @property
    def data(self) -> dict[str, Any] | None:
        """Sets the body of the API request.

        Returns:
            The body of the create scan request.
        """
        variables = {
            "scan": {
                "title": self._title,
                "assetId": self._asset_id,
                "agentGroupDefinition": {
                    "name": self._agent_group_name,
                    "agents": self._agents,
                },
            }
        }
        return {"query": self.query, "variables": variables}
