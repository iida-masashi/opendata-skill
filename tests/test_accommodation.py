"""Tests for accommodation_fetcher.py (観光庁 宿泊旅行統計の推移表)."""
import io
from datetime import date
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from accommodation_fetcher import fetch_accommodation_data

PAGE = '<a href="/kankocho/content/001.xlsx">推移表［Excel:1.3MB］</a>'


def _workbook(old_values: list, new_values: list) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, year, values, note in [
        ("旧1-2", "令和7年", old_values, "※令和7年の数値は確定値"),
        ("1-1", "令和8年", new_values, "※令和8年の数値は速報値"),
    ]:
        ws = wb.create_sheet(name)
        ws.append(["題名"])
        ws.append([None, None, "（単位：人泊）"])
        ws.append([None, year])
        months = ["11月", "12月"] if name == "旧1-2" else ["1月", "2月"]
        ws.append([None, *months])
        ws.append(["全　国", *values])
        ws.append(["01北海道", *values])
        ws.append([note])
    # 旧シートにも「1月」の見出しが要る
    wb["旧1-2"]["B4"], wb["旧1-2"]["C4"] = "11月", "12月"
    wb["旧1-2"]["D4"] = "1月"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _responses(make_response, content: bytes, page: str = PAGE) -> list:
    return [make_response(content=page.encode()), make_response(content=content)]


@patch("accommodation_fetcher.requests.get")
def test_joins_old_and_new_sheets(mock_get: MagicMock, make_response) -> None:
    mock_get.side_effect = _responses(make_response, _workbook([10, 20], [30, None]))

    df = fetch_accommodation_data("北海道")

    assert df["date"].to_list() == [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]
    assert df["value"].to_list() == [10.0, 20.0, 30.0]
    assert df["is_preliminary"].to_list() == [False, False, True]
    assert mock_get.call_args.args[0] == "https://www.mlit.go.jp/kankocho/content/001.xlsx"


@pytest.mark.parametrize("bad", [[10, "-"], [10, None]])
@patch("accommodation_fetcher.requests.get")
def test_non_numeric_or_missing_month_raises(mock_get: MagicMock, make_response, bad) -> None:
    mock_get.side_effect = _responses(make_response, _workbook(bad, [30, None]))

    with pytest.raises(RuntimeError):
        fetch_accommodation_data()


@patch("accommodation_fetcher.requests.get")
def test_unknown_area_raises(mock_get: MagicMock, make_response) -> None:
    mock_get.side_effect = _responses(make_response, _workbook([10, 20], [30, 40]))

    with pytest.raises(ValueError, match="北海道"):
        fetch_accommodation_data("蝦夷")


@patch("accommodation_fetcher.requests.get")
def test_missing_link_raises(mock_get: MagicMock, make_response) -> None:
    mock_get.side_effect = _responses(make_response, b"", page="<p>no link</p>")

    with pytest.raises(RuntimeError, match="推移表"):
        fetch_accommodation_data()
