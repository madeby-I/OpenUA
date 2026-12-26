"""CKAN file selection: datasets that interleave two file series (FDMU: Perelik_SG_* and Mayno_*)."""

import pytest

from openua.recipes.base import RecipeError
from openua.recipes.ckan import pick_resource

RESOURCES = [
    {"id": "a", "name": "Perelik_SG_01_01_2026_n"},
    {"id": "b", "name": "Mayno_01_01_2026_n"},
    {"id": "c", "name": "Perelik_SG_01_07_2026_n"},
    {"id": "d", "name": "Mayno_01_07_2026_n"},
]


def test_name_contains_defaults_to_first_match() -> None:
    assert pick_resource(RESOURCES, {"name_contains": "perelik"})["id"] == "a"


def test_name_contains_with_index_picks_newest_match() -> None:
    # index -1 = the newest file of that series, even when another series was uploaded after it.
    assert pick_resource(RESOURCES, {"name_contains": "perelik", "index": -1})["id"] == "c"


def test_name_contains_without_match_fails() -> None:
    with pytest.raises(RecipeError):
        pick_resource(RESOURCES, {"name_contains": "zvit", "index": -1})
