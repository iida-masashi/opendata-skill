"""Tests for calendar_fetcher.py (日次カレンダー変数)."""
from datetime import date
from unittest.mock import MagicMock, patch

import polars as pl
import pytest
from calendar_fetcher import fetch_calendar_features

HOLIDAYS = pl.DataFrame(
    {
        "Date": [date(2025, 1, 1), date(2026, 9, 21), date(2027, 1, 1)],
        "Name": ["元日", "敬老の日", "元日"],
    }
)


def _rows(mock_holidays: MagicMock, start: str, end: str, **kwargs) -> dict[date, dict]:
    mock_holidays.return_value = HOLIDAYS
    return {r["date"]: r for r in fetch_calendar_features(start, end, **kwargs).to_dicts()}


@patch("calendar_fetcher.fetch_japan_holidays")
def test_payday_moves_before_weekend_and_counts_days_since(mock: MagicMock) -> None:
    # 2026-10-25 は日曜なので 10/23 (金) 払い
    rows = _rows(mock, "2026-10-01", "2026-10-31")

    assert [d for d, r in rows.items() if r["is_payday"]] == [date(2026, 10, 23)]
    assert rows[date(2026, 10, 23)]["days_since_payday"] == 0
    assert rows[date(2026, 10, 1)]["days_since_payday"] == 6  # 9/25 (金) から


@patch("calendar_fetcher.fetch_japan_holidays")
def test_pension_day_only_even_months(mock: MagicMock) -> None:
    # 2026-08-15 は土曜なので 8/14
    rows = _rows(mock, "2026-08-01", "2026-09-30")

    assert [d for d, r in rows.items() if r["is_pension_day"]] == [date(2026, 8, 14)]


@patch("calendar_fetcher.fetch_japan_holidays")
def test_business_day_holiday_and_school_holiday(mock: MagicMock) -> None:
    rows = _rows(mock, "2026-09-18", "2027-01-06", payday=31)

    assert rows[date(2026, 9, 21)]["is_holiday"] == 1
    assert rows[date(2026, 9, 21)]["value"] == 0
    assert rows[date(2026, 9, 18)]["value"] == 1
    assert rows[date(2026, 12, 31)]["value"] == 0
    assert rows[date(2026, 12, 30)]["is_payday"] == 1  # 月末払いは年末休業の前
    assert rows[date(2027, 1, 6)]["is_school_holiday"] == 1
    assert rows[date(2026, 12, 25)]["is_school_holiday"] == 0


@patch("calendar_fetcher.fetch_japan_holidays")
def test_year_without_holiday_data_raises(mock: MagicMock) -> None:
    mock.return_value = HOLIDAYS

    with pytest.raises(ValueError, match="祝日データ"):
        fetch_calendar_features("2028-01-01", "2028-01-31")


@patch("calendar_fetcher.fetch_japan_holidays")
def test_hub_returns_date_value(mock: MagicMock, hub) -> None:
    mock.return_value = HOLIDAYS

    df = hub.get_calendar_features("2026-10-01", "2026-10-07")

    assert df.height == 7
    assert {"date", "value", "is_payday"} <= set(df.columns)


@patch("calendar_fetcher.fetch_japan_holidays")
def test_next_month_payday_moved_into_range(mock: MagicMock) -> None:
    # 2027-01-01 払いは年末年始のため 2026-12-30 に前倒し
    rows = _rows(mock, "2026-12-01", "2026-12-31", payday=1)

    assert [d for d, r in rows.items() if r["is_payday"]] == [date(2026, 12, 1), date(2026, 12, 30)]
