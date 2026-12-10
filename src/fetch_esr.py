"""USDA FAS Export Sales Reporting (ESR) via the FAS Open Data API.

Weekly net sales, shipments, outstanding sales and accumulated exports by destination.
Base:    https://api.fas.usda.gov/api/esr/...  (key in header "X-Api-Key"); falls back to
         https://apps.fas.usda.gov/OpenData/api/esr/... (header "API_KEY"). See common.fas_get.
Secret:  FAS_API_KEY
Release: Thursdays 8:30 AM ET (Friday in holiday weeks). Units: metric tons.

ESR's marketYear parameter is taken from the /api/esr/datareleasedates endpoint, which lists the
current market year for each commodity, so the code never asks for a year that does not exist.
ESR's own year number is kept as esrMarketYear. The column marketYear is recomputed from the
first reporting week (a September week belongs to the marketing year starting that September),
so it uses PSD's start-year convention: marketYear 2025 = Sep 2025 to Aug 2026.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, fas_get, write_csv
from freshness import ET

RELEASES: list = []  # release times listed by the API, filled by current_market_years()

COMMODITIES = {"CORN": 401, "SOYBEANS": 801}
FIRST_MY = 2010


def current_market_years() -> dict[int, int]:
    """commodityCode -> latest marketYear with data, from ESR's release-date list."""
    rel = pd.DataFrame(fas_get("/api/esr/datareleasedates"))
    rel.columns = [c[0].lower() + c[1:] for c in rel.columns]
    code_col = next(c for c in rel.columns if c.lower() == "commoditycode")
    my_col = next(c for c in rel.columns if c.lower() == "marketyear")
    rel[code_col] = pd.to_numeric(rel[code_col], errors="coerce")
    rel[my_col] = pd.to_numeric(rel[my_col], errors="coerce")
    print("ESR release list columns:", list(rel.columns), rel.tail(2).to_dict("records"))
    for c in rel.columns:
        if "release" in c.lower():
            t = pd.to_datetime(rel[c], errors="coerce")
            RELEASES.extend(x for x in t.dropna())
    return rel.groupby(code_col)[my_col].max().astype(int).to_dict()


def main():
    countries = pd.DataFrame(fas_get("/api/esr/countries"))
    cty = dict(zip(countries["countryCode"], countries["countryName"].str.strip()))
    latest = current_market_years()

    out = DATA / "esr_weekly_by_country.csv"
    old = pd.read_csv(out) if out.exists() else pd.DataFrame()
    frames, errors = [], []
    for crop, code in COMMODITIES.items():
        cur = latest.get(code)
        if cur is None:
            errors.append(f"{crop}: code {code} not in ESR release list")
            continue
        for my in range(FIRST_MY, cur + 1):
            done = (not old.empty) and ((old["crop"] == crop) & (old["esrMarketYear"] == my)).any()
            if done and my < cur:
                continue  # closed marketing years do not change
            try:
                df = pd.DataFrame(fas_get(f"/api/esr/exports/commodityCode/{code}/allCountries/marketYear/{my}"))
            except Exception as e:
                errors.append(f"{crop} {my}: {e}")
                continue
            if not df.empty:
                frames.append(df.assign(crop=crop, esrMarketYear=my))
    for e in errors:
        print("ESR:", e)
    if not frames:
        raise SystemExit("ESR: no data returned")
    new = pd.concat(frames)
    new["country"] = new["countryCode"].map(cty)
    new["weekEndingDate"] = pd.to_datetime(new["weekEndingDate"])
    first = new.groupby(["crop", "esrMarketYear"])["weekEndingDate"].transform("min")
    new["marketYear"] = first.dt.year - (first.dt.month < 8).astype(int)
    new["weekEndingDate"] = new["weekEndingDate"].dt.date
    keep = ["crop", "marketYear", "esrMarketYear", "weekEndingDate", "countryCode", "country", "weeklyExports",
            "accumulatedExports", "outstandingSales", "grossNewSales", "currentMYNetSales",
            "currentMYTotalCommitment", "nextMYOutstandingSales", "nextMYNetSales"]
    new = new[[c for c in keep if c in new.columns]]
    if not old.empty:
        old = old[~(old.set_index(["crop", "esrMarketYear"]).index.isin(new.set_index(["crop", "esrMarketYear"]).index))]
        new = pd.concat([old, new])
    write_csv(new.sort_values(["crop", "marketYear", "weekEndingDate", "countryCode"]),
              "esr_weekly_by_country", "USDA FAS, U.S. Export Sales (ESR), via FAS Open Data API",
              release=release_of(pd.to_datetime(new["weekEndingDate"]).max()))


def release_of(week_end):
    """The API's release time for the report covering week_end: the first listed release after
    that Thursday and within two weeks of it. None when the list gives no such time."""
    now = pd.Timestamp.now(tz=ET).tz_localize(None)
    fits = sorted(t.tz_convert(ET).tz_localize(None) if t.tzinfo else t for t in RELEASES)
    fits = [t for t in fits if week_end < t <= week_end + pd.Timedelta(days=14) and t <= now]
    if not fits:
        print("ESR: no release time in the API list for week ending", week_end.date())
        return None
    return {"when": fits[0].to_pydatetime().replace(tzinfo=ET), "basis": "FAS Export Sales release list (API)"}


if __name__ == "__main__":
    main()
