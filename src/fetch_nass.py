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


def query(key: str, short_desc: str, freq: str, extra: dict | None = None) -> pd.DataFrame:
    params = {
        "key": key,
        "source_desc": "SURVEY",
        "agg_level_desc": "NATIONAL",
        "short_desc": short_desc,
        "freq_desc": freq,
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
        df = query(key, sd, "ANNUAL")
        df = df[df["reference_period_desc"] == "YEAR"]  # final estimate; in-season forecasts say "YEAR - AUG FORECAST"
        rows.append(df.assign(crop=crop)[["crop", "year", "value"]])
    prod = pd.concat(rows).rename(columns={"value": "production_bu"})
    write_csv(prod.sort_values(["crop", "year"]), "nass_us_production",
              "USDA NASS Quick Stats, Crop Production (annual)")

    rows = []
    for crop, sd in SERIES["us_mya_price"].items():
        df = query(key, sd, "MARKETING YEAR")
        rows.append(df.assign(crop=crop)[["crop", "year", "value"]])
    mya = pd.concat(rows).rename(columns={"value": "mya_price_usd_bu"})
    write_csv(mya.sort_values(["crop", "year"]), "nass_us_mya_price",
              "USDA NASS Quick Stats, Agricultural Prices, marketing-year average price received")

    rows = []
    for crop, sd in SERIES["us_mya_price"].items():
        df = query(key, sd, "MONTHLY", {"year__GE": "2000"})
        rows.append(df.assign(crop=crop)[["crop", "year", "reference_period_desc", "value"]])
    monthly = pd.concat(rows).rename(columns={"reference_period_desc": "month", "value": "price_usd_bu"})
    write_csv(monthly.sort_values(["crop", "year"]), "nass_us_monthly_price",
              "USDA NASS Quick Stats, Agricultural Prices, monthly price received")


if __name__ == "__main__":
    main()
