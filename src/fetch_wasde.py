"""USDA WASDE report data (no key): the U.S. corn and soybean supply and use tables as published.

  Page:    https://www.usda.gov/oce/commodity-markets/wasde/historical-wasde-report-data
  Files:   one CSV per monthly report, e.g. oce-wasde-report-data-2026-11.csv (some carry -V2).
  Release: WASDE is out at noon ET on the dates in config/release_calendar.yml; OCE posts the CSV
           the day after, so these tables trail the report by about a day.

Columns: WasdeNumber, ReportDate, ReportTitle, Attribute, ReliabilityProjection, Commodity, Region,
MarketYear, ProjEstFlag, AnnualQuarterFlag, Value, Unit, ReleaseDate, ReleaseTime, ForecastYear,
ForecastMonth. The script keeps the "U.S. ..." supply and use tables for corn and soybeans, annual
rows only, from each monthly file, and appends them to data/wasde_us_balance.csv so the site can
show the change from the prior month's report and fill older marketing years.
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from common import DATA, get, write_csv

PAGE = "https://www.usda.gov/oce/commodity-markets/wasde/historical-wasde-report-data"
FILE_BASE = "https://www.usda.gov/sites/default/files/documents/"
FIRST_RUN_MONTHS = 14          # enough months to show a final year and the prior-month change
COMMODITIES = {"corn": "Corn", "soybeans": "Soybeans"}
KEEP = ["ForecastYear", "ForecastMonth", "ReportDate", "ReleaseDate", "ReportTitle", "Commodity",
        "Attribute", "MarketYear", "ProjEstFlag", "Value", "Unit", "order"]


def month_links() -> dict[tuple[int, int], str]:
    """(year, month) -> newest file URL listed on the page (a -V2 file replaces the first one)."""
    links = {}
    try:
        html = get(PAGE).text
        for m in re.finditer(r'href="([^"]*oce-wasde-report-data-(\d{4})-(\d{2})(?:-V(\d+))?\.csv)"', html):
            url, y, mo, v = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4) or 1)
            if url.startswith("/"):
                url = "https://www.usda.gov" + url
            if (y, mo) not in links or v >= links[(y, mo)][1]:
                links[(y, mo)] = (url, v)
    except Exception as e:  # the page layout or host may change; fall back to the file-name pattern
        print(f"::warning::WASDE data page not read ({e!r}); trying file names directly")
    if not links:
        t = date.today()
        for k in range(FIRST_RUN_MONTHS):
            y, mo = divmod(t.year * 12 + t.month - 1 - k, 12)
            links[(y, mo + 1)] = (f"{FILE_BASE}oce-wasde-report-data-{y}-{mo + 1:02d}.csv", 1)
    return {k: v[0] for k, v in links.items()}


def us_rows(raw: bytes) -> pd.DataFrame:
    d = pd.read_csv(io.BytesIO(raw), dtype=str, encoding_errors="replace")
    d.columns = [c.strip() for c in d.columns]
    d = d.reset_index(names="order")
    for c in ("ReportTitle", "Commodity", "Region", "AnnualQuarterFlag", "ReliabilityProjection", "Attribute"):
        d[c] = d[c].fillna("").str.strip()
    us = d[d["ReportTitle"].str.startswith("U.S.") & (d["Region"] == "United States")
           & d["Commodity"].str.lower().isin(COMMODITIES) & (d["ReliabilityProjection"] == "")
           & d["AnnualQuarterFlag"].str.lower().isin(["annual", ""])]
    us = us.assign(Commodity=us["Commodity"].str.lower().map(COMMODITIES),
                   Value=pd.to_numeric(us["Value"].str.replace(",", ""), errors="coerce"))
    return us[KEEP]


def main():
    path = DATA / "wasde_us_balance.csv"
    old = pd.read_csv(path, dtype={"ForecastYear": int, "ForecastMonth": int}) if path.exists() else pd.DataFrame()
    have = set(zip(old["ForecastYear"], old["ForecastMonth"])) if not old.empty else set()
    links = month_links()
    newest = sorted(links)[-FIRST_RUN_MONTHS:]
    # Always re-read the two newest months (a corrected -V2 file can replace a month); fetch older
    # months only when they are not stored yet.
    want = [k for k in newest if k not in have or k in newest[-2:]]
    frames, failed = [], []
    for y, mo in want:
        try:
            f = us_rows(get(links[(y, mo)], timeout=180).content)
            if f.empty:
                raise RuntimeError("no U.S. corn or soybean rows")
            frames.append(f.assign(ForecastYear=y, ForecastMonth=mo))
            print(f"WASDE {y}-{mo:02d}: {len(f)} U.S. rows")
        except Exception as e:
            failed.append(f"{y}-{mo:02d}")
            print(f"WASDE {y}-{mo:02d}: not read ({e})")
    if not frames:
        raise SystemExit(f"WASDE: no monthly file could be read ({', '.join(failed)})")
    new = pd.concat(frames)
    latest = new[(new.ForecastYear * 12 + new.ForecastMonth) == (new.ForecastYear * 12 + new.ForecastMonth).max()]
    for crop, g in latest.groupby("Commodity"):
        print(f"WASDE {crop} attributes:", list(dict.fromkeys(g.sort_values("order")["Attribute"])))
        print(f"WASDE {crop} years:", sorted(g["MarketYear"].dropna().unique()), "flags:",
              sorted(g["ProjEstFlag"].dropna().unique()))
    if not old.empty:
        months = set(zip(new.ForecastYear, new.ForecastMonth))
        old = old[[k not in months for k in zip(old.ForecastYear, old.ForecastMonth)]]
        new = pd.concat([old, new])
    write_csv(new.sort_values(["ForecastYear", "ForecastMonth", "Commodity", "order"]), "wasde_us_balance",
              "USDA OCE, WASDE report data (CSV), U.S. corn and soybean supply and use")


if __name__ == "__main__":
    main()
