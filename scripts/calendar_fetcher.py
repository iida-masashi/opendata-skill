"""需要予測用の日次カレンダー変数（祝日・営業日・給料日・年金支給日・学校の長期休暇）。

将来の値も確定するので、予測期間の外生変数としてそのまま使える。
"""
import argparse
from collections.abc import Sequence
from datetime import date, timedelta

import polars as pl
from api_utils import cli_entry, default_date_range, save_output
from holiday_fetcher import fetch_japan_holidays

# 公立学校の長期休暇の目安 (開始 MM-DD, 終了 MM-DD)。実際は自治体・年度で異なる。
DEFAULT_SCHOOL_HOLIDAYS: tuple[tuple[str, str], ...] = (
    ("03-25", "04-05"),  # 春休み
    ("07-21", "08-31"),  # 夏休み
    ("12-26", "01-06"),  # 冬休み（年をまたぐ）
)


def _is_bank_closed(day: date, holidays: set[date]) -> bool:
    year_end = (day.month, day.day) in {(12, 31), (1, 1), (1, 2), (1, 3)}
    return day.weekday() >= 5 or day in holidays or year_end


def _previous_business_day(day: date, holidays: set[date]) -> date:
    while _is_bank_closed(day, holidays):
        day -= timedelta(days=1)
    return day


def _pay_date(year: int, month: int, payday: int, holidays: set[date]) -> date:
    """payday 日（月末を超える場合は月末）。銀行休業日なら直前の営業日。"""
    month_end = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return _previous_business_day(month_end.replace(day=min(payday, month_end.day)), holidays)


def _in_periods(day: date, periods: Sequence[tuple[str, str]]) -> bool:
    md = day.strftime("%m-%d")
    return any(
        start <= md <= end if start <= end else md >= start or md <= end
        for start, end in periods
    )


def fetch_calendar_features(
    start_date: str | None = None,
    end_date: str | None = None,
    payday: int = 25,
    school_holidays: Sequence[tuple[str, str]] = DEFAULT_SCHOOL_HOLIDAYS,
    output_file: str | None = None,
) -> pl.DataFrame:
    """
    start_date〜end_date（両端を含む、YYYY-MM-DD）の日次カレンダー変数を返す。

    - value: 営業日（土日・祝日・年末年始 12/31〜1/3 以外）なら 1。月次に sum すると営業日数。
    - is_payday: 毎月 payday 日（31 は月末払い）。銀行休業日なら直前の営業日。
    - is_pension_day: 偶数月15日。銀行休業日なら直前の営業日。
    - is_school_holiday: school_holidays の (開始 MM-DD, 終了 MM-DD) に入る日。

    祝日は内閣府の公表分（翌年まで）を使う。範囲外の年は祝日を判定できないので ValueError。
    """
    if not 1 <= payday <= 31:
        raise ValueError(f"payday must be 1-31, got {payday}")
    default_start, default_end = default_date_range(start_date, end_date, 365)
    start = date.fromisoformat(default_start)
    end = date.fromisoformat(default_end)
    if start > end:
        raise ValueError(f"start_date {start} is after end_date {end}")

    holiday_df = fetch_japan_holidays()
    holidays = set(holiday_df["Date"].to_list())
    first_year, last_year = min(holidays).year, max(holidays).year
    if start.year <= first_year or end.year > last_year:
        raise ValueError(
            f"祝日データがあるのは {first_year}〜{last_year} 年です。"
            f"{first_year + 1}-01-01〜{last_year}-12-31 の範囲で指定してください。"
        )

    # days_since_payday のために前月の給料日から作る
    previous = start.replace(day=1) - timedelta(days=1)
    paydays: list[date] = []
    pension_days: set[date] = set()
    year, month = previous.year, previous.month
    # 翌月の支払日が前倒しで期間内に入ることがあるので、end の翌月まで作る
    after_end = (end.year + end.month // 12, end.month % 12 + 1)
    while (year, month) <= after_end:
        paydays.append(_pay_date(year, month, payday, holidays))
        if month % 2 == 0:
            pension_days.add(_pay_date(year, month, 15, holidays))
        year, month = year + month // 12, month % 12 + 1
    payday_set = set(paydays)

    rows = []
    last_payday: date | None = None
    pending = iter(paydays)
    upcoming = next(pending, None)
    day = start
    while day <= end:
        while upcoming is not None and upcoming <= day:
            last_payday, upcoming = upcoming, next(pending, None)
        is_business_day = not _is_bank_closed(day, holidays)
        rows.append(
            {
                "date": day,
                "value": int(is_business_day),
                "weekday": day.isoweekday(),
                "is_holiday": int(day in holidays),
                "is_day_off": int(not is_business_day),
                "is_payday": int(day in payday_set),
                "days_since_payday": (day - last_payday).days if last_payday else None,
                "is_pension_day": int(day in pension_days),
                "is_school_holiday": int(_in_periods(day, school_holidays)),
            }
        )
        day += timedelta(days=1)

    df = pl.DataFrame(rows, infer_schema_length=None)
    save_output(df, output_file)
    return df


def main() -> None:
    parser = argparse.ArgumentParser(description="Build daily Japanese calendar features.")
    parser.add_argument("--start", help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", help="End date (YYYY-MM-DD)")
    parser.add_argument("--payday", type=int, default=25, help="Payday of month (31 = month end)")
    parser.add_argument("--out", default="calendar_features.csv", help="Output CSV filename")

    args = parser.parse_args()
    fetch_calendar_features(args.start, args.end, args.payday, output_file=args.out)


if __name__ == "__main__":
    cli_entry(main)
