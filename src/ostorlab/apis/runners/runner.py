"""API runner base class.
API runners for example : Public API Runner, Authenticated API Runner, inherit from the base class
to access the different features.
This module also has classes for authentication errors, API response errors, etc"""

import abc
from typing import Any

import httpx

from ostorlab import configuration_manager as config_manager
from ostorlab.apis import request as api_request

REQUEST_TIMEOUT = 80


class Error(Exception):
    """Base Error Class"""


class ResponseError(Error):
    """Response Error.

    Attributes:
        status_code: The HTTP status code of the error response, when the error came from a
            non-200 status. None for a GraphQL error embedded in a 200 response.
    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        """Constructs the response error.

        Args:
            message: The error message.
            status_code: The HTTP status code of the error response, when known.
        """
        super().__init__(message)
        self.status_code = status_code


class UnauthorizedError(ResponseError):
    """The API rejected the provided authentication credentials."""


class APIRunner(abc.ABC):
    """Handles API calls and behind the scenes operations."""

    def __init__(
        self,
        proxy: str | None = None,
        verify: bool = True,
        endpoint: str | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        """Constructs the necessary attributes for the object.

        Args:
            proxy: The proxy through which a request is made. Defaults to None.
            verify: Whether to verify the TLS certificate. Defaults to True.
            endpoint: The API endpoint, None to use the runner default endpoint.
            timeout: Seconds to wait for each request. Defaults to REQUEST_TIMEOUT.
        """
        self._proxy = proxy
        self._verify = verify
        self._endpoint = endpoint
        self._timeout = timeout
        self._configuration_manager: config_manager.ConfigurationManager = (
            config_manager.ConfigurationManager()
        )

    @property
    def endpoint(self) -> str:
        """API endpoint."""
        raise NotImplementedError("Missing implementation")

    @abc.abstractmethod
    def execute(self, request: api_request.APIRequest) -> dict[str, Any]:
        """Executes a request using the GraphQL API.

        Args:
            request: The request to be executed

        Raises:
            ResponseError: When the API returns an error

        Returns:
            The API response
        """
        raise NotImplementedError("Missing implementation")

    def _sent_request(
        self, request: api_request.APIRequest, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        """Sends an API request."""
        with httpx.Client(proxy=self._proxy, verify=self._verify) as client:
            return client.post(
                self.endpoint,
                data=request.data,
                files=request.files,
                headers=headers,
                timeout=self._timeout,
            )
