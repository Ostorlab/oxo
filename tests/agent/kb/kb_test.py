"""Unit test for KB resolution."""

import json
import pathlib

import pytest

from ostorlab.agent.kb import kb


def testkbGetAttribute_whenMappingExists_returnsEntry() -> None:
    """Test KB resolves correctly and returns a valid entry."""
    entry = kb.KB.WEB_XSS

    assert entry.title is not None
    assert entry.risk_rating is not None
    assert entry.short_description is not None
    assert entry.description is not None
    assert entry.recommendation is not None


def testkbGetAttribute_whenMappingDoNotExists_raisesValueError() -> None:
    """Test KB resolution fails with a `ValueError`."""
    with pytest.raises(ValueError):
        _ = kb.KB.RANDOM_FAKE_KEY


def testKbGetAttribute_whenEntryIsInAMappingFile_returnsMappedStandard() -> None:
    """Test an entry carries the standards of the `CATEGORIES/<KEY>.json` mapping files."""
    kb_path = pathlib.Path(kb.__file__).parent / kb.KB_FOLDER
    mapping_file = json.loads(
        (kb_path / kb.CATEGORIES_FOLDER / "ISO_27001_2022.json").read_text(
            encoding="utf-8"
        )
    )
    entry_folder, category_keys = next(iter(mapping_file["mappings"].items()))
    entry_name = pathlib.PurePosixPath(entry_folder).name

    entry = getattr(kb.KB, entry_name)

    assert entry.category_groups is not None
    groups = {group["key"]: group["categories"] for group in entry.category_groups}
    assert set(category_keys).issubset(set(groups["ISO_27001_2022"]))


def testKbGetAttribute_forEveryMappedEntry_returnsEveryMappedControl() -> None:
    """Test every entry of every bundled `CATEGORIES/<KEY>.json` file carries its mapped controls."""
    kb_path = pathlib.Path(kb.__file__).parent / kb.KB_FOLDER
    mapping_paths = sorted((kb_path / kb.CATEGORIES_FOLDER).glob("*.json"))
    expected: dict[str, dict[str, set[str]]] = {}
    for mapping_path in mapping_paths:
        mapping_file = json.loads(mapping_path.read_text(encoding="utf-8"))
        for entry_folder, category_keys in mapping_file["mappings"].items():
            expected.setdefault(entry_folder.strip("/"), {}).setdefault(
                mapping_file["key"], set()
            ).update(category_keys)
    errors: list[str] = []

    for entry_folder, standards in sorted(expected.items()):
        meta_path = kb_path / entry_folder / kb.META_JSON
        if meta_path.is_file() is False:
            errors.append(f"{entry_folder} is not a KB entry")
            continue
        entry = getattr(kb.KB, pathlib.PurePosixPath(entry_folder).name)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if entry.title != meta["title"]:
            errors.append(f"{entry_folder} resolves to another entry: {entry.title}")
            continue
        groups = {
            group["key"]: set(group["categories"])
            for group in entry.category_groups or []
        }
        for standard_key, category_keys in sorted(standards.items()):
            missing = sorted(category_keys - groups.get(standard_key, set()))
            if len(missing) > 0:
                errors.append(f"{entry_folder} misses {standard_key} {missing}")

    assert len(mapping_paths) > 0
    assert errors == []


def testLoadCategoryMappings_whenFilesMapTheSameEntry_mergesWithoutDuplicates(
    tmp_path: pathlib.Path,
) -> None:
    """Test mapping files are merged per entry folder and per standard."""
    categories_path = tmp_path / kb.CATEGORIES_FOLDER
    categories_path.mkdir()
    (categories_path / "STD_A.json").write_text(
        json.dumps(
            {
                "key": "STD_A",
                "controls": ["A_1", "A_2"],
                "mappings": {"WEB/_HIGH/WEB_XSS/": ["A_1", "A_2", "A_1"]},
            }
        ),
        encoding="utf-8",
    )
    (categories_path / "STD_B.json").write_text(
        json.dumps(
            {
                "key": "STD_B",
                "controls": ["B_1"],
                "mappings": {"WEB/_HIGH/WEB_XSS": ["B_1"], "WEB/_LOW/OTHER": ["B_1"]},
            }
        ),
        encoding="utf-8",
    )

    mapped_categories = kb.load_category_mappings(tmp_path)

    assert mapped_categories == {
        "WEB/_HIGH/WEB_XSS": {"STD_A": ["A_1", "A_2"], "STD_B": ["B_1"]},
        "WEB/_LOW/OTHER": {"STD_B": ["B_1"]},
    }


def testLoadCategoryMappings_whenNoCategoriesFolder_returnsEmptyMapping(
    tmp_path: pathlib.Path,
) -> None:
    """Test a KB without mapping files maps nothing."""
    assert kb.load_category_mappings(tmp_path) == {}


def testMergeCategories_whenStandardInBothSources_mergesWithoutMutatingInputs() -> None:
    """Test `meta.json` categories and mapped categories are merged into a new dict."""
    categories = {"OWASP_TOP_10": ["A03"], "PCI_STANDARDS": ["REQ_6"]}
    mapped_categories = {"OWASP_TOP_10": ["A03", "A05"], "ISO_27001_2022": ["A_8"]}

    merged = kb.merge_categories(categories, mapped_categories)

    assert merged == {
        "OWASP_TOP_10": ["A03", "A05"],
        "PCI_STANDARDS": ["REQ_6"],
        "ISO_27001_2022": ["A_8"],
    }
    assert categories == {"OWASP_TOP_10": ["A03"], "PCI_STANDARDS": ["REQ_6"]}
    assert mapped_categories == {
        "OWASP_TOP_10": ["A03", "A05"],
        "ISO_27001_2022": ["A_8"],
    }
