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


def query(key: str, short_desc: str | None, extra: dict | None = None) -> pd.DataFrame:
    """All national survey rows for one series. Frequency is filtered in pandas, because
    Quick Stats answers HTTP 400 (not an empty list) when a filter matches nothing."""
    params = {
        "key": key,
        "source_desc": "SURVEY",
        "agg_level_desc": "NATIONAL",
        "format": "JSON",
    }
    if short_desc:
        params["short_desc"] = short_desc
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
    if extras(key):
        raise SystemExit(1)

LAND = {
    "Cropland value": "AG LAND, CROPLAND - ASSET VALUE, MEASURED IN $ / ACRE",
    "Cropland cash rent": "AG LAND, CROPLAND - RENT, CASH, MEASURED IN $ / ACRE",
}


def land_values(key):
    """Cropland value and cash rent per acre, U.S. and Indiana (Land Values report, August)."""
    rows = []
    for label, sd in LAND.items():
        for geo, extra in (("United States", {}), ("Indiana", {"agg_level_desc": "STATE", "state_alpha": "IN"})):
            d = query(key, sd, extra)
            d = d[(d["freq_desc"] == "ANNUAL") & (d["reference_period_desc"] == "YEAR")]
            rows.append(d.assign(series=label, geography=geo)[["series", "geography", "year", "value"]])
    out = pd.concat(rows).rename(columns={"value": "usd_per_acre"})
    write_csv(out.sort_values(["series", "geography", "year"]), "nass_land_values",
              "USDA NASS Quick Stats, Land Values (cropland value and cash rent per acre)")


def price_indexes(key):
    """Index of prices received (all farm commodities) and prices paid (all items), annual."""
    d = query(key, None, {"commodity_desc": "COMMODITY TOTALS", "statisticcat_desc__LIKE": "INDEX FOR PRICE"})
    print("NASS index series found:", sorted(d["short_desc"].unique()) if not d.empty else "none")
    d = d[(d["freq_desc"] == "ANNUAL") & (d["reference_period_desc"] == "YEAR")]
    sd = d["short_desc"]
    received = sd.str.match(r"COMMODITY TOTALS - INDEX FOR PRICE RECEIVED, 2011 = 100$")
    paid = sd.str.contains("INDEX FOR PRICE PAID, 2011 = 100") & sd.str.contains("INTEREST")
    paid_any = sd.str.contains("INDEX FOR PRICE PAID, 2011 = 100")
    if not paid.any():
        paid = paid_any
    pick = d[received].assign(index="Prices received")
    pp = d[paid]
    if pp["short_desc"].nunique() > 1:  # keep the broadest "all items" series
        pp = pp[pp["short_desc"] == min(pp["short_desc"].unique(), key=len)]
    out = pd.concat([pick, pp.assign(index="Prices paid")])
    if out.empty:
        raise SystemExit("NASS price indexes: no matching series")
    write_csv(out[["index", "short_desc", "year", "value"]].sort_values(["index", "year"]), "nass_price_indexes",
              "USDA NASS Quick Stats, Agricultural Prices, indexes of prices received and paid (2011 = 100)")


def soybean_crush(key):
    """Monthly soybeans crushed (NASS Fats and Oils: Oilseed Crushings)."""
    d = query(key, None, {"commodity_desc": "SOYBEANS", "year__GE": "2010"})
    d = d[(d["freq_desc"] == "MONTHLY") & d["short_desc"].str.contains("CRUSH")]
    print("NASS crush series found:", sorted(d["short_desc"].unique()))
    d = d[d["short_desc"].str.contains("TONS")]
    if d.empty:
        raise SystemExit("NASS soybean crush: no monthly series in tons")
    d = d[d["short_desc"] == d["short_desc"].value_counts().index[0]]
    out = d[["short_desc", "year", "reference_period_desc", "value"]].rename(
        columns={"reference_period_desc": "month", "value": "tons"})
    write_csv(out.sort_values(["year"]), "nass_soybean_crush",
              "USDA NASS Quick Stats, Fats and Oils: Oilseed Crushings, soybeans crushed (monthly)")


def extras(key):
    failed = False
    for fn in (land_values, price_indexes, soybean_crush):
        try:
            fn(key)
        except Exception as e:
            print(f"::warning::NASS {fn.__name__} failed: {e}")
            failed = True
    return failed


if __name__ == "__main__":
    main()
