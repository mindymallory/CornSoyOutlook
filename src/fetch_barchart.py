"""Barchart OnDemand getHistory: daily settles of new-crop soybean and corn futures.

API docs: https://www.barchart.com/ondemand/api/getHistory
Secret:   BARCHART_API_KEY (optional: without it this script skips and the other charts still build)
Contracts: November soybeans (ZSX), December corn (ZCZ) and July Chicago wheat (ZWN) of each planting
           year, the contracts that price the crop farmers are deciding to plant. Wheat is optional: a
           year keeps its corn and soybean row when no wheat bars come back. Barchart symbols use a two-digit year
           (ZSX26 = November 2026); a year is accepted only when the returned bars fall in the window
           asked for, so a symbol that maps to another decade cannot slip in.
Window:   January 1 to March 1 of the planting year (the weeks before Prospective Plantings).
          Also: the February average (the crop-insurance projected-price window for corn and soybeans,
          used for the July wheat contract too) and, for July wheat, the August 15 to September 14
          average of the year before (the fall window when winter wheat is sown).
Nearby:   Barchart's front-month symbols (ZC*0 corn, ZS*0 soybeans; ZC*1 and ZS*1 tried if those
          return nothing), the last 200 trading days, written to barchart_nearby.csv.
Heating oil: NYMEX NY Harbor ULSD front month (HO*0, HO*1 if that returns nothing), the last 200
          trading days, written to barchart_heating_oil.csv (dollars per gallon).
Output:   one row per planting year with the window's average daily close of each contract, plus a
          row for the next planting year holding the latest close, if its window has not started.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

import pandas as pd

from common import HTTPError, get, optional_env, write_csv

HOSTS = ["https://ondemand.websol.barchart.com", "https://marketdata.websol.barchart.com"]
FIRST_YEAR = 2000
_host = None


def history(key: str, symbol: str, start: date, end: date) -> pd.DataFrame:
    """Daily bars for one contract between two dates; empty when Barchart has none."""
    global _host
    params = {"apikey": key, "symbol": symbol, "type": "daily",
              "startDate": start.strftime("%Y%m%d"), "endDate": end.strftime("%Y%m%d")}
    errors = []
    for host in ([_host] if _host else HOSTS):
        try:
            js = get(f"{host}/getHistory.json", params=params, tries=2).json()
        except HTTPError as e:
            errors.append(f"{host}: {str(e).split(' for ')[0]}")
            continue
        status = js.get("status", {})
        if status.get("code") not in (200, 204):
            errors.append(f"{host}: {status.get('code')} {status.get('message')}")
            continue
        _host = host
        d = pd.DataFrame(js.get("results") or [])
        if d.empty:
            return d
        d["date"] = pd.to_datetime(d["tradingDay"])
        d["close"] = pd.to_numeric(d["close"], errors="coerce")
        return d[["date", "close"]].dropna()
    raise RuntimeError("; ".join(errors) or "no host answered")


def window_avg(key, symbol, start, end):
    d = history(key, symbol, start, end)
    if d.empty:
        return None
    d = d[(d.date >= pd.Timestamp(start)) & (d.date <= pd.Timestamp(end))]
    return (d.close.mean(), len(d), d.date.max()) if len(d) else None


def _avg(d, start, end):
    """(mean close, trading days, last date) of daily bars between two dates, or None."""
    if d is None or d.empty:
        return None
    d = d[(d.date >= pd.Timestamp(start)) & (d.date <= pd.Timestamp(end))]
    return (d.close.mean(), len(d), d.date.max()) if len(d) else None


def nearby(key, today):
    """Last 200 trading days of the front-month corn and soybean contracts."""
    parts = []
    for crop, root in (("Corn", "ZC"), ("Soybeans", "ZS")):
        for sym in (f"{root}*0", f"{root}*1"):
            try:
                d = history(key, sym, today - timedelta(days=330), today)
            except Exception as e:
                print(f"::warning::Barchart {sym}: {e}")
                continue
            if not d.empty:
                parts.append(d.sort_values("date").tail(200).assign(crop=crop, symbol=sym))
                break
    if not parts:
        print("::warning::Barchart nearby: no bars for ZC*0, ZC*1, ZS*0 or ZS*1")
        return
    df = pd.concat(parts)
    print(f"Barchart nearby: {df.groupby('crop').date.agg(['min', 'max', 'count']).to_string()}")
    write_csv(df.assign(date=df.date.dt.date.astype(str))[["crop", "symbol", "date", "close"]],
              "barchart_nearby", "Barchart OnDemand getHistory (CBOT nearby corn and soybean futures)")


def heating_oil(key, today):
    """Last 200 trading days of the front-month NYMEX heating oil (ULSD) contract."""
    for sym in ("HO*0", "HO*1"):
        try:
            d = history(key, sym, today - timedelta(days=330), today)
        except Exception as e:
            print(f"::warning::Barchart {sym}: {e}")
            continue
        if not d.empty:
            d = d.sort_values("date").tail(200)
            print(f"Barchart heating oil {sym}: {d.date.min():%Y-%m-%d} to {d.date.max():%Y-%m-%d}, {len(d)} days")
            write_csv(d.assign(symbol=sym, date=d.date.dt.date.astype(str))[["symbol", "date", "close"]],
                      "barchart_heating_oil", "Barchart OnDemand getHistory (NYMEX nearby heating oil futures)")
            return
    print("::warning::Barchart heating oil: no bars for HO*0 or HO*1")


def main():
    key = optional_env("BARCHART_API_KEY", "the futures charts")
    if not key:
        return
    today = date.today()
    nearby(key, today)
    try:
        heating_oil(key, today)
    except Exception as e:
        print(f"::warning::Barchart heating oil: {e!r}")
    rows, missing = [], []
    for y in range(FIRST_YEAR, today.year + 2):
        start, end = date(y, 1, 1), date(y, 3, 1)
        if start > today:  # window not started: record the latest close instead
            rows_now = {}
            for crop, root in (("soybeans", "ZSX"), ("corn", "ZCZ"), ("wheat", "ZWN")):
                sym = f"{root}{y % 100:02d}"
                try:
                    d = history(key, sym, today - timedelta(days=20), today)
                except Exception as e:
                    print(f"::warning::Barchart {sym}: {e}")
                    d = pd.DataFrame()
                if not d.empty:
                    rows_now[crop] = (sym, d.iloc[-1])
            if "soybeans" in rows_now and "corn" in rows_now:
                (ss, s), (cs, c) = rows_now["soybeans"], rows_now["corn"]
                ws, w = rows_now.get("wheat", (None, None))
                fall = None
                if date(y - 1, 9, 14) <= today:  # winter wheat for this year is already sown
                    try:
                        fall = _avg(history(key, f"ZWN{y % 100:02d}", date(y - 1, 8, 1), date(y - 1, 9, 30)),
                                    date(y - 1, 8, 15), date(y - 1, 9, 14))
                    except Exception as e:
                        print(f"::warning::Barchart ZWN{y % 100:02d} fall window: {e}")
                rows.append(dict(year=y, soy_symbol=ss, corn_symbol=cs, soy_close=s.close, corn_close=c.close,
                                 wheat_symbol=ws, wheat_close=None if w is None else w.close,
                                 days=1, through=min(s.date, c.date).date().isoformat(), window="latest close",
                                 corn_feb=None, soy_feb=None, wheat_feb=None,
                                 wheat_fall=None if fall is None else round(fall[0], 4)))
            continue
        got, feb, fall = {}, {}, None
        feb_start, feb_end = date(y, 2, 1), date(y, 3, 1) - timedelta(days=1)
        for crop, root in (("soybeans", "ZSX"), ("corn", "ZCZ"), ("wheat", "ZWN")):
            sym = f"{root}{y % 100:02d}"
            first = date(y - 1, 8, 1) if crop == "wheat" else start  # wheat also needs the fall before
            try:
                d = history(key, sym, first, min(end, today))
            except Exception as e:
                print(f"::warning::Barchart {sym}: {e}")
                d = pd.DataFrame()
            got[crop] = (sym, _avg(d, start, min(end, today)))
            feb[crop] = _avg(d, feb_start, feb_end) if today >= feb_end else None
            if crop == "wheat":
                fall = _avg(d, date(y - 1, 8, 15), date(y - 1, 9, 14))
            time.sleep(0.3)
        (ss, s), (cs, c), (ws, w) = got["soybeans"], got["corn"], got["wheat"]
        if s is None or c is None:
            missing.append(str(y))
            continue
        r4 = lambda v: None if v is None else round(v[0], 4)
        rows.append(dict(year=y, soy_symbol=ss, corn_symbol=cs, soy_close=round(s[0], 4), corn_close=round(c[0], 4),
                         wheat_symbol=ws, wheat_close=r4(w),
                         days=min(s[1], c[1]), through=min(s[2], c[2]).date().isoformat(),
                         window="Jan 1 to Mar 1" if end <= today else "Jan 1 to date",
                         corn_feb=r4(feb["corn"]), soy_feb=r4(feb["soybeans"]), wheat_feb=r4(feb["wheat"]),
                         wheat_fall=r4(fall)))
    if missing:
        print("Barchart: no bars in the Jan 1 to Mar 1 window for planting years", ", ".join(missing))
    if not rows:
        raise SystemExit("Barchart: no rows; see the messages above (key entitlement, host, symbols)")
    df = pd.DataFrame(rows)
    df["soy_corn_ratio"] = (df.soy_close / df.corn_close).round(4)
    df["wheat_corn_ratio"] = (pd.to_numeric(df.wheat_close) / df.corn_close).round(4)
    if df.wheat_close.isna().all():
        print("::warning::Barchart: no July wheat (ZWN) bars; the acreage model needs them")
    print(f"Barchart host: {_host}; years {df.year.min()} to {df.year.max()}; sample:\n{df.tail(4).to_string()}")
    write_csv(df, "barchart_newcrop_futures", "Barchart OnDemand getHistory (CBOT November soybeans, December corn, July wheat)")


if __name__ == "__main__":
    main()
