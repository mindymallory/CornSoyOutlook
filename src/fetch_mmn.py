"""USDA AMS Market News (MyMarketNews / MARS API): fertilizer prices and Indiana grain bids.

API docs: https://mymarketnews.ams.usda.gov/mymarketnews-api  (free key; HTTP basic auth with the
          key as the user name and an empty password)
Secret:   MMN_API_KEY (optional: without it this script skips and the other charts still build)
Reports:
  3195  Illinois Production Cost Report (bi-weekly, Thursday): retail fertilizer prices, $/ton.
  3463  Indiana Grain Bids (daily, Indianapolis office): cash bids and basis by region.

The report layouts are read as AMS returns them; every column is kept so the site builder can
pick the right fields, and the field names are printed to the Actions log on each run.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import requests

from common import SESSION, optional_env, write_csv

API = "https://marsapi.ams.usda.gov/services/v1.2/reports/"

REPORTS = {
    # name: (slug id, first year, source text)
    "mmn_illinois_production_cost": (3195, 2018, "USDA AMS Market News, Illinois Production Cost Report (3195)"),
    "mmn_indiana_grain_bids": (3463, 2020, "USDA AMS Market News, Indiana Grain Bids (3463)"),
}


def pull(key: str, slug: int, start: date, end: date) -> pd.DataFrame:
    q = f"report_begin_date={start:%m/%d/%Y}:{end:%m/%d/%Y}"
    r = SESSION.get(f"{API}{slug}", params={"q": q, "allSections": "true"}, auth=(key, ""), timeout=180)
    if r.status_code != 200:
        raise RuntimeError(f"MMN {slug} {start.year}: HTTP {r.status_code}: {r.text[:200]}")
    js = r.json()
    # allSections=true returns a list of sections, each with "results"; without it, a dict.
    sections = js if isinstance(js, list) else [js]
    frames = []
    for s in sections:
        res = s.get("results", []) if isinstance(s, dict) else []
        if res:
            frames.append(pd.DataFrame(res).assign(section=s.get("reportSection", "")))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def main():
    key = optional_env("MMN_API_KEY", "the fertilizer price and Indiana basis charts")
    if not key:
        return
    today = date.today()
    for name, (slug, first, source) in REPORTS.items():
        parts = []
        for y in range(first, today.year + 1):  # one call per year keeps each response small
            try:
                d = pull(key, slug, date(y, 1, 1), min(date(y, 12, 31), today))
                if not d.empty:
                    parts.append(d)
            except (RuntimeError, requests.RequestException, ValueError) as e:
                print(f"::warning::{e}")
        if not parts:
            print(f"::warning::MMN {slug}: no rows returned")
            continue
        df = pd.concat(parts, ignore_index=True)
        df = df.loc[:, df.notna().any()]  # drop columns that are always empty
        print(f"MMN {slug} columns: {list(df.columns)}")
        for c in ("commodity", "class", "section"):
            if c in df:
                print(f"MMN {slug} {c} values: {sorted(df[c].dropna().astype(str).unique())[:40]}")
        write_csv(df, name, source)


if __name__ == "__main__":
    main()
