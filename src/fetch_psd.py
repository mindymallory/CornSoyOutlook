"""USDA FAS PSD (Production, Supply and Distribution) via the FAS OpenData API.

Covers: world and country balance sheets (Brazil production, top exporters, world and
world-ex-China stocks-to-use) and the U.S. balance sheet as published in WASDE.
Base:    https://api.fas.usda.gov/api/psd/...  (key in header "X-Api-Key"); falls back to
         https://apps.fas.usda.gov/OpenData/api/psd/... (header "API_KEY"). See common.fas_get.
Signup:  https://apps.fas.usda.gov/opendatawebv2/#/signup
Secret:  FAS_API_KEY
Release: PSD updates at noon ET on WASDE days.

Only the last three marketing years are re-pulled each run; older years are kept from data/.
"""
from __future__ import annotations

import pandas as pd

from datetime import date

from common import DATA, fas_get, marketing_year_now, write_csv
from freshness import wasde_release

COMMODITIES = {"CORN": "0440000", "SOYBEANS": "2222000"}
FIRST_MY = 1976


def fetch_year(code: str, year: int) -> pd.DataFrame:
    return pd.DataFrame(fas_get(f"/api/psd/commodity/{code}/country/all/year/{year}"))


def pick(df: pd.DataFrame, *names: str) -> str:
    """Return the first column whose name matches one of names, ignoring case."""
    low = {c.lower(): c for c in df.columns}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    raise KeyError(f"none of {names} in columns {list(df.columns)}")


def main():
    attrs = pd.DataFrame(fas_get("/api/psd/commodityAttributes"))
    countries = pd.DataFrame(fas_get("/api/psd/countries"))
    attr_name = dict(zip(attrs[pick(attrs, "attributeId")], attrs[pick(attrs, "attributeName")].str.strip()))
    cty_name = dict(zip(countries[pick(countries, "countryCode")], countries[pick(countries, "countryName")].str.strip()))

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
                df = fetch_year(code, y)
            except Exception as e:  # MY+1 does not exist before May
                print(f"skip {crop} {y}: {e}")
                continue
            if df.empty:
                continue
            frames.append(df.assign(crop=crop))
    if not frames:
        raise SystemExit("PSD: no data returned for any year; check the FAS key and host messages above")
    new = pd.concat(frames)
    release = psd_vintage(new)
    new["attribute"] = new["attributeId"].map(attr_name)
    new["country"] = new["countryCode"].map(cty_name)
    keep = ["crop", "commodityCode", "countryCode", "country", "marketYear", "attribute", "unitId", "value"]
    new = new[keep]
    # The API returns some fields as text; match the saved file's types so the refresh replaces
    # those years instead of appending a second copy.
    new["marketYear"] = pd.to_numeric(new["marketYear"]).astype(int)
    new["value"] = pd.to_numeric(new["value"], errors="coerce")
    if not old.empty:
        old = old[~(old["crop"].isin(new["crop"].unique()) & old["marketYear"].isin(new["marketYear"].unique()))]
        new = pd.concat([old, new])
    new = new.drop_duplicates(["crop", "countryCode", "marketYear", "attribute"], keep="last")
    write_csv(new.sort_values(["crop", "countryCode", "marketYear", "attribute"]), "psd_country_balance",
              "USDA FAS, Production, Supply and Distribution (PSD) database, via FAS OpenData API",
              release=release)


def psd_vintage(raw: pd.DataFrame):
    """PSD records carry calendarYear and month: the release they come from. USDA posts each
    month's PSD update on that month's WASDE day, so the release time is the WASDE time."""
    print("PSD record columns:", list(raw.columns))
    low = {c.lower(): c for c in raw.columns}
    if "calendaryear" not in low or "month" not in low:
        print("PSD: records carry no release month")
        return None
    ym = pd.to_numeric(raw[low["calendaryear"]], errors="coerce") * 100 + pd.to_numeric(raw[low["month"]], errors="coerce")
    if ym.dropna().empty:
        return None
    y, m = divmod(int(ym.max()), 100)
    t = wasde_release(y, m)
    return {"when": t, "vintage": f"{date(y, m, 1):%B %Y} PSD update", "key": f"{y}-{m:02d}",
            "basis": "release month on the PSD records; USDA posts PSD with that month's WASDE (noon ET)"}


if __name__ == "__main__":
    main()
