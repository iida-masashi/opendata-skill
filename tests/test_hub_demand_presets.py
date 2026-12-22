"""消費者態度指数・燃料小売価格の Hub プリセット。"""
from datetime import date
from unittest.mock import patch

import polars as pl
import pytest

RAW = pl.DataFrame(
    {"date": ["2026年10月", "2026年2月"], "value": ["35.8", "34.0"]}
)


def test_consumer_confidence_is_typed_and_sorted(hub) -> None:
    with patch.object(hub, "get_estat", return_value=RAW) as mock:
        df = hub.get_consumer_confidence()

    assert df["date"].to_list() == [date(2026, 2, 1), date(2026, 10, 1)]
    assert df["value"].to_list() == [34.0, 35.8]
    mock.assert_called_once_with(stats_data_id="0003446462", cdCat01="1060")


def test_fuel_price_selects_item_and_area(hub) -> None:
    with patch.object(hub, "get_estat", return_value=RAW) as mock:
        hub.get_fuel_price("kerosene", area="27100")

    mock.assert_called_once_with(stats_data_id="0003421913", cdCat02="03701", cdArea="27100")


def test_unknown_fuel_raises(hub) -> None:
    with pytest.raises(ValueError, match="fuel"):
        hub.get_fuel_price("diesel")
