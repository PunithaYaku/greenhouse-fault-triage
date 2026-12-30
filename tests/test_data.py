import copy

import pytest

from generate_data import generate
from prepare import check_rows, read_rows, split_by_site
from schema import FEATURES, GROUP_COLUMN, LABELS

from conftest import ROOT


@pytest.fixture(scope="module")
def rows():
    return read_rows(ROOT / "data" / "greenhouse_faults.csv")


def test_committed_dataset_matches_the_generator(rows):
    fresh = [{key: str(value) for key, value in row.items()} for row in generate()]
    assert rows == fresh


def test_no_site_appears_on_both_sides(rows):
    train, holdout = split_by_site(rows)
    assert not {row[GROUP_COLUMN] for row in train} & {row[GROUP_COLUMN] for row in holdout}
    assert len(train) + len(holdout) == len(rows)
    assert {row["fault_type"] for row in holdout} == set(LABELS)


@pytest.mark.parametrize("column, value", [("fault_type", "alien"), ("ph_error", "40")])
def test_bad_rows_stop_the_pipeline(rows, column, value):
    broken = copy.deepcopy(rows[:5])
    broken[2][column] = value
    with pytest.raises(ValueError, match="line 4"):
        check_rows(broken)


def test_missing_column_stops_the_pipeline(rows):
    broken = [{key: value for key, value in row.items() if key != "ph_error"} for row in rows[:5]]
    with pytest.raises(ValueError, match="ph_error"):
        check_rows(broken)


def test_dataset_has_no_personal_columns(rows):
    assert set(rows[0]) == {GROUP_COLUMN, "fault_type", *FEATURES}
