"""USDA NASS Quick Stats API: U.S. production, marketing-year average price, monthly prices.

API docs: https://quickstats.nass.usda.gov/api  (free key; 50,000-record cap per call)
Secret:   NASS_API_KEY
Release:  Crop Production (noon ET, WASDE days), Agricultural Prices (3 PM ET, end of month),
          Crop Progress (4 PM ET Mondays, Apr-Nov)
"""
from __future__ import annotations

import pandas as pd

from common import get, require_env, write_csv

API = "https://quickstats.nass.usda.gov/api/api_GET/"

# short_desc strings are NASS's own series names (check with get_param_values if a call returns 0 rows)
SERIES = {
    "us_production": {
        "CORN": "CORN, GRAIN - PRODUCTION, MEASURED IN BU",
        "SOYBEANS": "SOYBEANS - PRODUCTION, MEASURED IN BU",
    },
    "us_mya_price": {
        "CORN": "CORN, GRAIN - PRICE RECEIVED, MEASURED IN $ / BU",
        "SOYBEANS": "SOYBEANS - PRICE RECEIVED, MEASURED IN $ / BU",
    },
}


def query(key: str, short_desc: str, extra: dict | None = None) -> pd.DataFrame:
    """All national survey rows for one series. Frequency is filtered in pandas, because
    Quick Stats answers HTTP 400 (not an empty list) when a filter matches nothing."""
    params = {
        "key": key,
        "source_desc": "SURVEY",
        "agg_level_desc": "NATIONAL",
        "short_desc": short_desc,
        "format": "JSON",
    }
    params.update(extra or {})
    js = get(API, params=params).json()
    df = pd.DataFrame(js.get("data", []))
    if df.empty:
        return df
    df["value"] = pd.to_numeric(df["Value"].str.replace(",", ""), errors="coerce")
    return df


def main():
    key = require_env("NASS_API_KEY")

    rows = []
    for crop, sd in SERIES["us_production"].items():
        df = query(key, sd)
        df = df[(df["freq_desc"] == "ANNUAL") & (df["reference_period_desc"] == "YEAR")]  # final estimate; in-season forecasts say "YEAR - AUG FORECAST"
        rows.append(df.assign(crop=crop)[["crop", "year", "value"]])
    prod = pd.concat(rows).rename(columns={"value": "production_bu"})
    write_csv(prod.sort_values(["crop", "year"]), "nass_us_production",
              "USDA NASS Quick Stats, Crop Production (annual)")

    # Price received: one pull per crop, split into marketing-year averages and monthly prices.
    # MYA rows carry reference_period_desc "MARKETING YEAR"; monthly rows carry "JAN".."DEC".
    mya_rows, mon_rows = [], []
    for crop, sd in SERIES["us_mya_price"].items():
        df = query(key, sd)
        mya_rows.append(df[df["reference_period_desc"] == "MARKETING YEAR"].assign(crop=crop)[["crop", "year", "value"]])
        m = df[(df["freq_desc"] == "MONTHLY") & (df["year"].astype(int) >= 2000)]
        mon_rows.append(m.assign(crop=crop)[["crop", "year", "reference_period_desc", "value"]])
    mya = pd.concat(mya_rows).rename(columns={"value": "mya_price_usd_bu"})
    if mya.empty:
        raise SystemExit("NASS: no marketing-year price rows; check reference_period_desc values")
    write_csv(mya.sort_values(["crop", "year"]), "nass_us_mya_price",
              "USDA NASS Quick Stats, Agricultural Prices, marketing-year average price received")
    monthly = pd.concat(mon_rows).rename(columns={"reference_period_desc": "month", "value": "price_usd_bu"})
    write_csv(monthly.sort_values(["crop", "year"]), "nass_us_monthly_price",
              "USDA NASS Quick Stats, Agricultural Prices, monthly price received")

if __name__ == "__main__":
    main()
