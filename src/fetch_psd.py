"""USDA FAS PSD (Production, Supply and Distribution) via the FAS OpenData API.

Covers: world and country balance sheets (Brazil production, top exporters, world and
world-ex-China stocks-to-use) and the U.S. balance sheet as published in WASDE.
Base:    https://apps.fas.usda.gov/OpenData/api/psd/...   (key in header "API_KEY")
Signup:  https://apps.fas.usda.gov/opendatawebv2/#/signup
Secret:  FAS_API_KEY
Release: PSD updates at noon ET on WASDE days.

Only the last three marketing years are re-pulled each run; older years are kept from data/.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, get, marketing_year_now, require_env, write_csv

BASE = "https://apps.fas.usda.gov/OpenData/api/psd"
COMMODITIES = {"CORN": "0440000", "SOYBEANS": "2222000"}
FIRST_MY = 1976


def fetch_year(headers, code: str, year: int) -> pd.DataFrame:
    js = get(f"{BASE}/commodity/{code}/country/all/year/{year}", headers=headers).json()
    return pd.DataFrame(js)


def main():
    headers = {"API_KEY": require_env("FAS_API_KEY"), "Accept": "application/json"}

    attrs = pd.DataFrame(get(f"{BASE}/commodityAttributes", headers=headers).json())
    countries = pd.DataFrame(get(f"{BASE}/countries", headers=headers).json())
    attr_name = dict(zip(attrs.iloc[:, 0], attrs.iloc[:, 1]))  # attributeId -> attributeName
    cty_name = dict(zip(countries["countryCode"], countries["countryName"]))

    out = DATA / "psd_country_balance.csv"
    old = pd.read_csv(out, dtype={"commodityCode": str}) if out.exists() else pd.DataFrame()
    last = marketing_year_now()  # current MY; PSD also carries MY+1 from May WASDE onward
    years_refresh = range(last - 2, last + 2)

    frames = []
    for crop, code in COMMODITIES.items():
        have = set(old.loc[old.get("crop", pd.Series(dtype=str)) == crop, "marketYear"]) if not old.empty else set()
        for y in range(FIRST_MY, last + 2):
            if y in have and y not in years_refresh:
                continue
            try:
                df = fetch_year(headers, code, y)
            except Exception as e:  # MY+1 does not exist before May
                print(f"skip {crop} {y}: {e}")
                continue
            if df.empty:
                continue
            frames.append(df.assign(crop=crop))
    if not frames:
        print("PSD: nothing new")
        return
    new = pd.concat(frames)
    new["attribute"] = new["attributeId"].map(attr_name)
    new["country"] = new["countryCode"].map(cty_name)
    keep = ["crop", "commodityCode", "countryCode", "country", "marketYear", "attribute", "unitId", "value"]
    new = new[keep]
    if not old.empty:
        old = old[~(old["crop"].isin(new["crop"].unique()) & old["marketYear"].isin(new["marketYear"].unique()))]
        new = pd.concat([old, new])
    write_csv(new.sort_values(["crop", "countryCode", "marketYear", "attribute"]), "psd_country_balance",
              "USDA FAS, Production, Supply and Distribution (PSD) database, via FAS OpenData API")


if __name__ == "__main__":
    main()
