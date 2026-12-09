"""USDA FAS Export Sales Reporting (ESR) via the FAS OpenData API.

Weekly net sales, shipments, outstanding sales and accumulated exports by destination.
Base:    https://apps.fas.usda.gov/OpenData/api/esr/...   (key in header "API_KEY")
Secret:  FAS_API_KEY
Release: Thursdays 8:30 AM ET (Friday in holiday weeks). Units: metric tons.
ESR marketing year for corn and soybeans runs Sep 1 - Aug 31.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, get, marketing_year_now, require_env, write_csv

BASE = "https://apps.fas.usda.gov/OpenData/api/esr"
COMMODITIES = {"CORN": 401, "SOYBEANS": 801}  # confirm against /api/esr/commodities on first run
FIRST_MY = 2010


def main():
    headers = {"API_KEY": require_env("FAS_API_KEY"), "Accept": "application/json"}
    countries = pd.DataFrame(get(f"{BASE}/countries", headers=headers).json())
    cty = dict(zip(countries["countryCode"], countries["countryName"].str.strip()))

    out = DATA / "esr_weekly_by_country.csv"
    old = pd.read_csv(out) if out.exists() else pd.DataFrame()
    cur = marketing_year_now()
    frames = []
    for crop, code in COMMODITIES.items():
        for my in range(FIRST_MY, cur + 2):
            done = (not old.empty) and ((old["crop"] == crop) & (old["marketYear"] == my)).any()
            if done and my < cur:
                continue  # closed marketing years do not change
            js = get(f"{BASE}/exports/commodityCode/{code}/allCountries/marketYear/{my}", headers=headers).json()
            df = pd.DataFrame(js)
            if df.empty:
                continue
            frames.append(df.assign(crop=crop, marketYear=my))
    if not frames:
        return
    new = pd.concat(frames)
    new["country"] = new["countryCode"].map(cty)
    new["weekEndingDate"] = pd.to_datetime(new["weekEndingDate"]).dt.date
    keep = ["crop", "marketYear", "weekEndingDate", "countryCode", "country", "weeklyExports",
            "accumulatedExports", "outstandingSales", "currentMYNetSales", "currentMYTotalCommitment",
            "nextMYOutstandingSales", "nextMYNetSales"]
    new = new[[c for c in keep if c in new.columns]]
    if not old.empty:
        old = old[~(old.set_index(["crop", "marketYear"]).index.isin(new.set_index(["crop", "marketYear"]).index))]
        new = pd.concat([old, new])
    write_csv(new.sort_values(["crop", "marketYear", "weekEndingDate", "countryCode"]),
              "esr_weekly_by_country", "USDA FAS, U.S. Export Sales (ESR), via FAS OpenData API")


if __name__ == "__main__":
    main()
