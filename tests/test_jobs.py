"""The quarterly job's quarter rule: the last quarter that has ended."""

import importlib.util
from datetime import date
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "quarterly", Path(__file__).parents[1] / "jobs" / "quarterly.py"
)
quarterly = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quarterly)


@pytest.mark.parametrize(
    ("today", "quarter"),
    [
        (date(2027, 1, 15), "2026q4"),
        (date(2026, 4, 15), "2026q1"),
        (date(2026, 10, 15), "2026q3"),
        (date(2026, 12, 31), "2026q3"),
    ],
)
def test_last_ended_quarter(today: date, quarter: str) -> None:
    assert quarterly.last_ended_quarter(today) == quarter
