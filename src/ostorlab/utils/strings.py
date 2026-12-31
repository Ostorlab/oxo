"""Utils to generate and manipulate strings."""

import json
import random
import string
from typing import Any

HIDDEN_VALUE = "<hidden>"
# Message fields that hold a credential.
CREDENTIAL_FIELDS = frozenset(
    {"password", "script", "private_key", "device_session_token"}
)
# Message fields that list items with a `value`, which can hold a credential or a session.
CREDENTIAL_ITEMS_FIELDS = frozenset(
    {"headers", "extra_headers", "cookies", "localstorage_items"}
)


def random_string(length: int, alphabet: str = string.ascii_lowercase) -> str:
    """Generates a random string of a specified length.

    Args:
        length: Length of the string to generate.
        alphabet: The alphabet used to generate the random string, defaults to ascii lower case.

    Returns:
        Randomly generated string.
    """
    if length <= 0:
        raise ValueError(f"Invalid string length: {length}")

    result = "".join(random.choice(alphabet) for _ in range(length))
    return result


def _format_field(name: str, value: Any) -> Any:
    """Format the value of a field, and hide it when the field can hold a credential."""
    if name in CREDENTIAL_FIELDS:
        return HIDDEN_VALUE
    if name in CREDENTIAL_ITEMS_FIELDS and isinstance(value, list):
        return [
            _format_data({**item, "value": HIDDEN_VALUE})
            if isinstance(item, dict) and "value" in item
            else _format_data(item)
            for item in value
        ]
    return _format_data(value)


def _format_data(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _format_field(k, v) for k, v in data.items()}
    elif isinstance(data, list):
        return [_format_data(v) for v in data]
    elif isinstance(data, bytes):
        return f"<bytes of length {len(data)}>"
    elif isinstance(data, str):
        if len(data) > 4096:
            return f"{data[:256]}... <string of length {len(data)}>"
        else:
            return data
    else:
        return data


def format_dict(dict_obj: dict[str, Any]) -> str:
    """Format message for logging, filtering out large values and hiding credentials."""
    filtered_data = _format_data(dict_obj)
    return json.dumps(filtered_data, indent=2)
