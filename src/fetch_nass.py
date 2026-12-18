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
    if "load_time" not in df:  # when NASS loaded the record; write_csv reads it as the release time
        df["load_time"] = None
    return df


def main():
    key = require_env("NASS_API_KEY")

    rows = []
    for crop, sd in SERIES["us_production"].items():
        df = query(key, sd)
        df = df[(df["freq_desc"] == "ANNUAL") & (df["reference_period_desc"] == "YEAR")]  # final estimate; in-season forecasts say "YEAR - AUG FORECAST"
        rows.append(df.assign(crop=crop)[["crop", "year", "value", "load_time"]])
    prod = pd.concat(rows).rename(columns={"value": "production_bu"})
    write_csv(prod.sort_values(["crop", "year"]), "nass_us_production",
              "USDA NASS Quick Stats, Crop Production (annual)")

    # Price received: one pull per crop, split into marketing-year averages and monthly prices.
    # MYA rows carry reference_period_desc "MARKETING YEAR"; monthly rows carry "JAN".."DEC".
    mya_rows, mon_rows = [], []
    for crop, sd in SERIES["us_mya_price"].items():
        df = query(key, sd)
        mya_rows.append(df[df["reference_period_desc"] == "MARKETING YEAR"].assign(crop=crop)[["crop", "year", "value", "load_time"]])
        m = df[(df["freq_desc"] == "MONTHLY") & (df["year"].astype(int) >= 2000)]
        mon_rows.append(m.assign(crop=crop)[["crop", "year", "reference_period_desc", "value", "load_time"]])
    mya = pd.concat(mya_rows).rename(columns={"value": "mya_price_usd_bu"})
    if mya.empty:
        raise SystemExit("NASS: no marketing-year price rows; check reference_period_desc values")
    write_csv(mya.sort_values(["crop", "year"]), "nass_us_mya_price",
              "USDA NASS Quick Stats, Agricultural Prices, marketing-year average price received")
    monthly = pd.concat(mon_rows).rename(columns={"reference_period_desc": "month", "value": "price_usd_bu"})
    write_csv(monthly.sort_values(["crop", "year"]), "nass_us_monthly_price",
              "USDA NASS Quick Stats, Agricultural Prices, monthly price received")
    planted(key)
    try:
        acreage_detail(key)
    except Exception as e:
        print(f"::warning::NASS acreage detail: {e}")
    if extras(key):
        raise SystemExit(1)


def planted(key):
    """U.S. planted acres, corn (all purposes), soybeans and all wheat: the latest estimate for each year."""
    rows = []
    for crop, sd in (("CORN", "CORN - ACRES PLANTED"), ("SOYBEANS", "SOYBEANS - ACRES PLANTED"),
                     ("WHEAT", "WHEAT - ACRES PLANTED")):
        d = safe_query(key, sd, {"year__GE": "1990"}, "planted acres")
        if d.empty:
            continue
        d = d[(d["freq_desc"] == "ANNUAL") & d["reference_period_desc"].str.startswith("YEAR")]
        # "YEAR" is the final estimate; before it, the newest forecast ("YEAR - NOV FORECAST" and so on).
        d = d.assign(final=d["reference_period_desc"] == "YEAR",
                     lt=pd.to_datetime(d["load_time"], errors="coerce"))
        d = d.sort_values(["year", "final", "lt"]).groupby("year").tail(1)
        rows.append(d.assign(crop=crop)[["crop", "year", "value", "reference_period_desc", "load_time"]])
    if not rows:
        print("::warning::NASS planted acres: no rows")
        return
    out = pd.concat(rows).rename(columns={"value": "planted_acres", "reference_period_desc": "estimate"})
    write_csv(out.sort_values(["crop", "year"]), "nass_us_planted_acres",
              "USDA NASS Quick Stats, planted acres (Acreage, Crop Production)")

# Series for the acreage model: every estimate NASS publishes for a year (March intentions,
# June Acreage, the final), wheat by class, and yields for trend-yield expected returns.
ACREAGE_DETAIL = [
    "CORN - ACRES PLANTED", "SOYBEANS - ACRES PLANTED", "WHEAT - ACRES PLANTED",
    "WHEAT, WINTER - ACRES PLANTED", "WHEAT, SPRING, (EXCL DURUM) - ACRES PLANTED",
    "WHEAT, SPRING, DURUM - ACRES PLANTED",
    "CORN, GRAIN - YIELD, MEASURED IN BU / ACRE", "SOYBEANS - YIELD, MEASURED IN BU / ACRE",
    "WHEAT - YIELD, MEASURED IN BU / ACRE",
]


def acreage_detail(key):
    """All annual estimates of the series above since 1990, each with its reference period
    ("YEAR - MAR ACREAGE" is Prospective Plantings; "YEAR" the final) and NASS load time."""
    rows = []
    for sd in ACREAGE_DETAIL:
        d = safe_query(key, sd, {"year__GE": "1990"}, sd)
        if d.empty:
            print(f"::warning::NASS acreage detail: no rows for {sd}")
            continue
        d = d[d["freq_desc"] == "ANNUAL"]
        print(f"NASS {sd}: reference periods {sorted(d['reference_period_desc'].unique())}")
        rows.append(d[["short_desc", "year", "reference_period_desc", "value", "load_time"]])
    if rows:
        write_csv(pd.concat(rows).sort_values(["short_desc", "year", "reference_period_desc"]),
                  "nass_acreage_detail",
                  "USDA NASS Quick Stats, planted acres by estimate (Prospective Plantings, Acreage, final), wheat by class, yields")


def safe_query(key, short_desc, extra, what):
    """query(), but a 400 (Quick Stats' answer to a filter that matches nothing) returns an empty frame."""
    try:
        return query(key, short_desc, extra)
    except Exception as e:
        print(f"NASS {what}: query {extra} returned {e}")
        return pd.DataFrame()


def annual(d):
    if d.empty:
        return d
    return d[(d["freq_desc"] == "ANNUAL") & (d["reference_period_desc"] == "YEAR")]


def land_values(key):
    """Cropland value and cash rent per acre, U.S. and Indiana (Land Values and Cash Rents reports)."""
    rows = []
    geos = (("United States", {}), ("Indiana", {"agg_level_desc": "STATE", "state_alpha": "IN"}))
    for geo, extra in geos:
        v = annual(safe_query(key, "AG LAND, CROPLAND - ASSET VALUE, MEASURED IN $ / ACRE", extra, "land value"))
        if not v.empty:
            rows.append(v.assign(series="Cropland value"))
        r = annual(safe_query(key, None, {**extra, "commodity_desc": "RENT", "year__GE": "1990"}, "cash rent"))
        if not r.empty:
            sd = r["short_desc"]
            print(f"NASS rent series found ({geo}):", sorted(sd.unique())[:30])
            r = r[sd.str.contains("CASH, CROPLAND") & sd.str.contains(r"\$ / ACRE") & ~sd.str.contains("IRRIGATED")]
            if not r.empty:
                r = r[r["short_desc"] == min(r["short_desc"].unique(), key=len)]
                rows.append(r.assign(series="Cropland cash rent"))
        for d in rows[-2:]:
            d["geography"] = geo
    if not rows:
        raise RuntimeError("NASS land values: no cropland value or cash rent rows")
    out = pd.concat(rows)[["series", "geography", "year", "value", "load_time"]].rename(columns={"value": "usd_per_acre"})
    out = out.drop_duplicates(["series", "geography", "year"])
    write_csv(out.sort_values(["series", "geography", "year"]), "nass_land_values",
              "USDA NASS Quick Stats, Land Values and Cash Rents (cropland, $ per acre)")


def price_indexes(key):
    """Index of prices received (all farm commodities) and prices paid (all items), annual, 2011 = 100."""
    rec = annual(safe_query(key, None, {"commodity_desc": "COMMODITY TOTALS", "year__GE": "1990"}, "prices received"))
    paid = annual(safe_query(key, None, {"sector_desc": "ECONOMICS", "group_desc": "PRICES PAID",
                                         "year__GE": "1990", "freq_desc": "ANNUAL"}, "prices paid"))
    for name, d in (("received", rec), ("paid", paid)):
        print(f"NASS index series ({name}):", "none" if d.empty else
              sorted(s for s in d["short_desc"].unique() if "INDEX" in s and ", 2011" in s
                     and any(w in s for w in ("TOTALS", "PRODUCTION", "ALL", "INTEREST"))))
    out = []
    if not rec.empty:
        r = rec[rec["short_desc"].str.contains("INDEX FOR PRICE RECEIVED, 2011")]
        if not r.empty:
            out.append(r[r["short_desc"] == min(r["short_desc"].unique(), key=len)].assign(index="Prices received"))
    if not paid.empty:
        p = paid[paid["short_desc"].str.contains("INDEX FOR PRICE PAID, 2011")]
        # The broadest index: PPITW (commodities, services, interest, taxes and wage rates), the
        # headline "prices paid" index in Agricultural Prices; then narrower fallbacks.
        sd = p["short_desc"]
        for m in (sd.str.startswith("PPITW"), sd.str.startswith("COMMODITY TOTALS") & sd.str.contains("INTEREST"),
                  sd.str.startswith("COMMODITY TOTALS"), sd.str.startswith("PRODUCTION ITEMS")):
            if m.any():
                p = p[m]
                break
        else:
            p = p.iloc[0:0]
        if not p.empty:
            out.append(p[p["short_desc"] == min(p["short_desc"].unique(), key=len)].assign(index="Prices paid"))
    if not out:
        raise RuntimeError("NASS price indexes: no matching series")
    out = pd.concat(out)
    write_csv(out[["index", "short_desc", "year", "value", "load_time"]].sort_values(["index", "year"]), "nass_price_indexes",
              "USDA NASS Quick Stats, Agricultural Prices, indexes of prices received and paid (2011 = 100)")


def soybean_crush(key):
    """Monthly soybeans crushed (NASS Fats and Oils: Oilseed Crushings)."""
    d = query(key, None, {"commodity_desc": "SOYBEANS", "year__GE": "2010", "freq_desc": "MONTHLY"})
    d = d[(d["freq_desc"] == "MONTHLY") & d["short_desc"].str.contains("CRUSH")]
    print("NASS crush series found:", sorted(d["short_desc"].unique()))
    d = d[d["short_desc"].str.contains("TONS")]
    if d.empty:
        raise RuntimeError("NASS soybean crush: no monthly series in tons")
    d = d[d["short_desc"] == d["short_desc"].value_counts().index[0]]
    out = d[["short_desc", "year", "reference_period_desc", "value", "load_time"]].rename(
        columns={"reference_period_desc": "month", "value": "tons"})
    write_csv(out.sort_values(["year"]), "nass_soybean_crush",
              "USDA NASS Quick Stats, Fats and Oils: Oilseed Crushings, soybeans crushed (monthly)")


OTHER_CROPS = ["SORGHUM", "COTTON", "BARLEY", "OATS", "SUNFLOWER", "CANOLA", "RICE", "PEANUTS", "RYE",
               "BEANS", "FLAXSEED", "MILLET", "LENTILS", "PEAS", "CHICKPEAS", "SUGARBEETS"]


def other_crops_planted(key):
    """Planted acres of the other principal crops that compete with corn, soybeans and wheat for land
    (research input for the acreage models; not shown on the site)."""
    rows = []
    for c in OTHER_CROPS:
        d = safe_query(key, None, {"commodity_desc": c, "statisticcat_desc": "AREA PLANTED", "year__GE": "1995"}, c)
        if d.empty:
            continue
        d = annual(d)
        d = d[d["short_desc"].str.endswith("- ACRES PLANTED") & (d["unit_desc"] == "ACRES")]
        if d.empty:
            continue
        dry = [x for x in d["short_desc"].unique() if "DRY EDIBLE" in x]
        sd = min(dry or d["short_desc"].unique(), key=len)  # dry beans and peas, not snap beans or green peas
        print(f"NASS other crops: {c} -> {sd}; {d['year'].min()}-{d['year'].max()}")
        rows.append(d[d["short_desc"] == sd][["commodity_desc", "short_desc", "year", "value", "load_time"]])
    if rows:
        write_csv(pd.concat(rows).sort_values(["commodity_desc", "year"]), "nass_other_crops_planted",
                  "USDA NASS Quick Stats, planted acres of other principal crops")


def extras(key):
    failed = False
    for fn in (land_values, price_indexes, soybean_crush, other_crops_planted):
        try:
            fn(key)
        except Exception as e:
            print(f"::warning::NASS {fn.__name__} failed: {e}")
            failed = True
    return failed


if __name__ == "__main__":
    main()
