"""観光庁「宿泊旅行統計調査」の推移表 Excel から延べ宿泊者数（月次・都道府県別）を取得する。"""
import argparse
import html
import io
import re
from datetime import date
from typing import Any
from urllib.parse import urljoin

import openpyxl
import polars as pl
import requests  # noqa: F401 - テストが accommodation_fetcher.requests.get を patch する
from api_utils import cli_entry, save_output
from api_utils import get_with_retry as _get_with_retry

PAGE_URL = "https://www.mlit.go.jp/kankocho/tokei_hakusyo/shukuhakutokei.html"

# (2025年以前のシート, 2026年以降のシート)
_SHEETS = {
    "total": ("旧1-2", "1-1"),
    "japanese": ("旧2-2", "2-1"),
    "foreign": ("旧3-2", "3-1"),
}
_ERA_BASE = {"平成": 1988, "令和": 2018}


def _find_workbook_url() -> str:
    """掲載ページから推移表 Excel のリンクを探す（ファイル名は番号なので固定しない）。"""
    response = _get_with_retry(PAGE_URL)
    page = response.content.decode("utf-8", errors="replace")
    links = {
        urljoin(PAGE_URL, html.unescape(href))
        for href, text in re.findall(r'<a[^>]+href="([^"]+\.xlsx)"[^>]*>(.*?)</a>', page, re.S)
        if "推移表" in re.sub(r"<[^>]+>|\s+", "", text)
    }
    if len(links) != 1:
        raise RuntimeError(f"推移表のリンクを1つに特定できません: {sorted(links)} ({PAGE_URL})")
    return links.pop()


def _era_year(label: str) -> int:
    match = re.fullmatch(r"(平成|令和)(\d+|元)年", label)
    if not match:
        raise RuntimeError(f"年の見出しを解釈できません: {label!r}")
    number = 1 if match[2] == "元" else int(match[2])
    return _ERA_BASE[match[1]] + number


def _text(cell: Any) -> str:
    return re.sub(r"\s+", "", str(cell)) if cell is not None else ""


def _parse_sheet(rows: list[tuple[Any, ...]], sheet: str, area: str) -> list[dict[str, Any]]:
    header = next((i for i, r in enumerate(rows) if "1月" in map(_text, r)), None)
    if header is None or header == 0:
        raise RuntimeError(f"シート {sheet}: 月の見出し行がありません")
    if not any("人泊" in _text(c) for r in rows[:header] for c in r):
        raise RuntimeError(f"シート {sheet}: 単位（人泊）の表記がありません")

    matches = [r for r in rows[header + 1 :] if re.sub(r"^\d{2}", "", _text(r[0])) == area]
    if not matches:
        names = [re.sub(r"^\d{2}", "", _text(r[0])) for r in rows[header + 1 :] if r[0]]
        raise ValueError(f"area {area!r} はありません。指定できる値: {[n for n in names if n[0] != '※']}")
    if len(matches) > 1:
        raise RuntimeError(f"シート {sheet}: {area} の行が複数あります")

    preliminary = {
        _era_year(label)
        for r in rows
        if "速報" in _text(r[0])
        for label in re.findall(r"(?:平成|令和)(?:\d+|元)年", _text(r[0]))
    }

    records: list[dict[str, Any]] = []
    year_label = ""
    for col in range(1, len(rows[header])):
        year_label = _text(rows[header - 1][col]) or year_label
        month = re.fullmatch(r"(\d{1,2})月", _text(rows[header][col]))
        value = matches[0][col]
        if not month or value is None or value == "":
            continue
        if not isinstance(value, (int, float)):
            raise RuntimeError(f"シート {sheet}: {area} の値が数値ではありません: {value!r}")
        year = _era_year(year_label)
        records.append(
            {
                "date": date(year, int(month[1]), 1),
                "value": float(value),
                "is_preliminary": year in preliminary,
            }
        )
    return records


def fetch_accommodation_data(
    area: str = "全国", guest: str = "total", output_file: str | None = None
) -> pl.DataFrame:
    """
    延べ宿泊者数（人泊）の月次系列を返す。

    - area: "全国" または都道府県名（"北海道"、"東京都" など）。
    - guest: "total" / "japanese" / "foreign"。
    - 2026年1月調査から層化基準が変わったため、前後の比較には段差が含まれる可能性がある。
    """
    if guest not in _SHEETS:
        raise ValueError(f"guest must be one of {list(_SHEETS)}, got {guest!r}")

    url = _find_workbook_url()
    print(f"Fetching accommodation statistics ({area}, {guest}) from {url}")
    workbook = openpyxl.load_workbook(
        io.BytesIO(_get_with_retry(url).content), read_only=True, data_only=True
    )

    records: list[dict[str, Any]] = []
    for sheet in _SHEETS[guest]:
        if sheet not in workbook.sheetnames:
            raise RuntimeError(f"シート {sheet} がありません: {workbook.sheetnames}")
        records += _parse_sheet(list(workbook[sheet].iter_rows(values_only=True)), sheet, area)

    df = pl.DataFrame(records).sort("date")
    # 列のずれや欠けは月の重複・抜けとして現れる
    expected = pl.date_range(df["date"].min(), df["date"].max(), "1mo", eager=True)
    if df["date"].to_list() != expected.to_list():
        raise RuntimeError("推移表の月が連続していません（重複または欠落があります）")
    df = df.with_columns(pl.lit(area).alias("area"), pl.lit(guest).alias("guest"))

    save_output(df, output_file)
    return df


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch monthly guest nights (Japan Tourism Agency).")
    parser.add_argument("--area", default="全国", help="全国 or prefecture name")
    parser.add_argument("--guest", default="total", choices=list(_SHEETS))
    parser.add_argument("--out", default="accommodation.csv", help="Output CSV filename")

    args = parser.parse_args()
    fetch_accommodation_data(args.area, args.guest, output_file=args.out)


if __name__ == "__main__":
    cli_entry(main)
