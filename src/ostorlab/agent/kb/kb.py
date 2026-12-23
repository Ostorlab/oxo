"""KB provides automatic mapping from the KB entry folder name to the meta content."""

import dataclasses
import functools
import json
import pathlib

KB_FOLDER = "KB"
META_JSON = "meta.json"
CATEGORIES_FOLDER = "CATEGORIES"
DESCRIPTION = "description.md"
RECOMMENDATION = "recommendation.md"


@dataclasses.dataclass
class Entry:
    """KB entry with information like title, risk rating and description."""

    title: str
    risk_rating: str
    references: dict[str, str]
    short_description: str = ""
    description: str = ""
    recommendation: str = ""
    security_issue: bool = False
    privacy_issue: bool = False
    has_public_exploit: bool = False
    targeted_by_malware: bool = False
    targeted_by_ransomware: bool = False
    targeted_by_nation_state: bool = False
    cvss_v3_vector: str = ""
    cvss_v4_vector: str = ""
    category_groups: list[dict[str, str | list[str]]] | None = None


@functools.cache
def load_category_mappings(kb_path: pathlib.Path) -> dict[str, dict[str, list[str]]]:
    """Load the per-standard mapping files of the KB, ``CATEGORIES/<KEY>.json``.

    Each file maps entry folders to the controls of one standard::

        {"key": "ISO_27001_2022", "controls": [...],
         "mappings": {"WEB_SERVICE/WEB/_HIGH/WEB_XSS": ["ISO27001_A_8_28"]}}

    Args:
        kb_path: Root folder of the KB.

    Returns:
        Category keys keyed by entry folder, relative to the KB root, then by standard key.
    """
    mapped_categories: dict[str, dict[str, list[str]]] = {}
    for mapping_path in sorted((kb_path / CATEGORIES_FOLDER).glob("*.json")):
        mapping_file = json.loads(mapping_path.read_text(encoding="utf-8"))
        group_key = mapping_file["key"]
        for entry_folder, category_keys in mapping_file["mappings"].items():
            entry_categories = mapped_categories.setdefault(entry_folder.strip("/"), {})
            group_categories = entry_categories.setdefault(group_key, [])
            for category_key in category_keys:
                if category_key not in group_categories:
                    group_categories.append(category_key)
    return mapped_categories


def merge_categories(
    categories: dict[str, list[str]], mapped_categories: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Merge the categories of an entry's ``meta.json`` with those of the mapping files.

    Args:
        categories: The ``categories`` object of the entry's ``meta.json``.
        mapped_categories: The entry's categories from the mapping files, keyed by standard key.

    Returns:
        A new dict; neither argument is modified.
    """
    merged = {key: list(values) for key, values in categories.items()}
    for group_key, category_keys in mapped_categories.items():
        group_categories = merged.setdefault(group_key, [])
        for category_key in category_keys:
            if category_key not in group_categories:
                group_categories.append(category_key)
    return merged


class MetaKB(type):
    """Handles KB mapping to appropriate folder."""

    def __getattr__(cls, item: str) -> Entry:
        kb_path = pathlib.Path(__file__).parent / KB_FOLDER
        paths = [f for f in kb_path.glob(f"**/{item}") if f.is_dir()]
        if not paths:
            raise ValueError(f"{item} does not exists.")
        entry_path = paths[0]
        if not (entry_path / META_JSON).exists():
            raise ValueError(f"{entry_path} does not have a mapping.")
        with (
            (entry_path / META_JSON).open(encoding="utf-8") as f,
            (entry_path / DESCRIPTION).open(encoding="utf-8") as d,
            (entry_path / RECOMMENDATION).open(encoding="utf-8") as r,
        ):
            meta = json.loads(f.read())
            entry_folder = entry_path.relative_to(kb_path).as_posix()
            categories = merge_categories(
                meta.get("categories", {}),
                load_category_mappings(kb_path).get(entry_folder, {}),
            )
            category_groups: list[dict[str, str | list[str]]] = [
                {"key": k, "categories": v} for k, v in categories.items()
            ]

            return Entry(
                title=meta.get("title"),
                risk_rating=meta.get("risk_rating"),
                short_description=meta.get("short_description"),
                description=d.read(),
                recommendation=r.read(),
                references=meta.get("references"),
                security_issue=meta.get("security_issue", False),
                privacy_issue=meta.get("privacy_issue", False),
                has_public_exploit=meta.get("has_public_exploit", False),
                targeted_by_malware=meta.get("targeted_by_malware", False),
                targeted_by_ransomware=meta.get("targeted_by_ransomware", False),
                targeted_by_nation_state=meta.get("targeted_by_nation_state", False),
                cvss_v3_vector=meta.get("cvss_v3_vector", ""),
                cvss_v4_vector=meta.get("cvss_v4_vector", ""),
                category_groups=category_groups,
            )


class KB(metaclass=MetaKB):
    """Vulnerability knowledge base dispatcher."""
