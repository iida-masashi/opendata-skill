"""Tests for gdelt_fetcher.py (GDELT 2.0 - APIキー不要、実API)."""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import polars as pl
import pytest
from gdelt_fetcher import SCM_RISK_THEMES, fetch_gdelt_data


def test_scm_risk_themes_defined() -> None:
    """SCMリスクテーマエイリアスが定義されている。"""
    for key in ["supply_chain", "port_congestion", "strike", "sanctions"]:
        assert key in SCM_RISK_THEMES


def test_scm_risk_themes_uppercase() -> None:
    """テーマコードは大文字。"""
    for val in SCM_RISK_THEMES.values():
        assert val.isupper() or "_" in val


@pytest.mark.integration
def test_fetch_real_api_timeline(tmp_path: Path) -> None:
    """実API: timelinevolinfo モードで時系列ボリュームが取得できる。"""
    out = str(tmp_path / "gdelt_real.csv")
    df = fetch_gdelt_data(
        query="supply chain",
        mode="timelinevolinfo",
        max_records=50,
        output_file=out,
    )
    # 空でもクラッシュしないこと、DataFrameが返ること
    assert isinstance(df, pl.DataFrame)


@patch("gdelt_fetcher.requests.get")
def test_fetch_mock_timeline(mock_get: MagicMock, tmp_path: Path) -> None:
    """モック: timelinevolinfo JSON レスポンスをパースできる。"""
    mock_resp = MagicMock()
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.json.return_value = {
        "timeline": [
            {"data": [
                {"date": "20260101T000000Z", "value": 123, "norm": 0.5},
                {"date": "20260102T000000Z", "value": 456, "norm": 0.8},
            ]}
        ]
    }
    mock_resp.raise_for_status = MagicMock()
    mock_get.return_value = mock_resp

    out = str(tmp_path / "gdelt_mock.csv")
    df = fetch_gdelt_data(query="test", mode="timelinevolinfo", output_file=out)
    assert df.height == 2
    assert Path(out).exists()


@patch("gdelt_fetcher.requests.get")
def test_fetch_mock_artlist(mock_get: MagicMock) -> None:
    """モック: artlist モードで記事一覧を取得できる。"""
    mock_resp = MagicMock()
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.json.return_value = {
        "articles": [
            {"url": "https://example.com/1", "title": "port closure", "seendate": "20260101T00Z"},
        ]
    }
    mock_resp.raise_for_status = MagicMock()
    mock_get.return_value = mock_resp

    df = fetch_gdelt_data(query="port", mode="artlist")
    assert df.height == 1


@patch("gdelt_fetcher.requests.get")
def test_fetch_with_theme_filter(mock_get: MagicMock) -> None:
    """テーマエイリアスがクエリに反映される。"""
    mock_resp = MagicMock()
    mock_resp.headers = {"Content-Type": "application/json"}
    mock_resp.json.return_value = {"timeline": [{"data": []}]}
    mock_resp.raise_for_status = MagicMock()
    mock_get.return_value = mock_resp

    fetch_gdelt_data(query="shipping", theme="port_congestion")
    called_params = mock_get.call_args[1]["params"]
    assert "PORT" in called_params["query"]


@patch("gdelt_fetcher.requests.get")
def test_fetch_http_error_raises(mock_get: MagicMock, make_response) -> None:
    """HTTPエラーは空DFに化けず例外として伝播する。"""
    import requests
    mock_get.return_value = make_response(text="Bad Request", status=400)

    with pytest.raises(requests.exceptions.HTTPError):
        fetch_gdelt_data(query="x")


@pytest.mark.parametrize("body", [
    # 実API (2026-10, query="a") の HTTP 200 / text/html 応答そのもの
    "Your query was too short or too long.\n",
    # 複数行のエラー文は旧実装の CSV パースで行データ化していた
    "<html><body>\nYour query was too short or too long.\nPlease refine your query.\n</body></html>\n",
])
@patch("gdelt_fetcher.requests.get")
def test_non_json_error_text_is_not_parsed_as_rows(mock_get: MagicMock, body: str, make_response) -> None:
    """format=json を要求しているので、非JSON（HTML/テキストのエラー文）は行データ・空DFにせず例外。"""
    mock_get.return_value = make_response(text=body)
    mock_get.return_value.headers["Content-Type"] = "text/html; charset=utf-8"

    with pytest.raises(RuntimeError, match="too short"):
        fetch_gdelt_data(query="a")


@patch("gdelt_fetcher.requests.get")
def test_nested_columns_are_saved_as_json_in_csv(mock_get: MagicMock, tmp_path: Path, make_response) -> None:
    """timelinevolinfo の toparts (記事リスト) は CSV では JSON 文字列、戻り値ではネスト型のまま。"""
    toparts = [{"url": "https://example.com/1", "title": '港湾, "閉鎖"'}]
    payload = {"timeline": [{"data": [
        {"date": "20260101T000000Z", "value": 0.5, "toparts": toparts},
        {"date": "20260102T000000Z", "value": 0.0, "toparts": []},
    ]}]}
    mock_get.return_value = make_response(text=json.dumps(payload))

    out = tmp_path / "gdelt_nested.csv"
    df = fetch_gdelt_data(query="test", output_file=str(out))

    assert df["toparts"].to_list() == [toparts, []]
    saved = pl.read_csv(out)
    assert [json.loads(v) for v in saved["toparts"]] == [toparts, []]
    assert saved["value"].to_list() == [0.5, 0.0]
