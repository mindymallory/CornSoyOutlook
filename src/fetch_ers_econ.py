"""USDA ERS farm-economy files (no key).

Commodity Costs and Returns, corn and soybeans: per-acre costs, value of production, yield and
harvest price by region, 1996 to the latest survey year.
  Page:    https://www.ers.usda.gov/data-products/commodity-costs-and-returns
  Release: annual history each October (next shown: 2027-05-03); cost-of-production forecasts
           for the current and next year update with it (next shown: 2027-06-17).
Farm Income and Wealth Statistics: net farm income and government payments, U.S. total.
  Page:    https://www.ers.usda.gov/data-products/farm-income-and-wealth-statistics/data-files-us-and-state-level-farm-income-and-wealth-statistics
  Release: February, September and December (next shown: 2027-02-04).

The file links carry ids and ?v= version tags that change with each release, so the script
reads each landing page and follows the current link.
"""
from __future__ import annotations

import io
import re
import zipfile

import pandas as pd

from common import get, write_csv

BASE = "https://www.ers.usda.gov"
CAR_PAGE = BASE + "/data-products/commodity-costs-and-returns"
FIW_PAGE = BASE + "/data-products/farm-income-and-wealth-statistics/data-files-us-and-state-level-farm-income-and-wealth-statistics"

FIW_VARIABLES = ["Net farm income", "Net cash farm income", "Direct government payments"]


def link(html: str, pattern: str, page: str) -> str:
    m = re.search(pattern, html)
    if not m:
        raise SystemExit(f"link {pattern!r} not found on {page}; the page layout may have changed")
    url = m.group(1).replace("&amp;", "&")
    return BASE + url if url.startswith("/") else url


def costs_and_returns():
    html = get(CAR_PAGE).text
    hist = []
    for crop in ("corn", "soybeans"):
        url = link(html, rf'href="([^"]*/media/\d+/{crop}\.csv[^"]*)"', CAR_PAGE)
        d = pd.read_csv(io.BytesIO(get(url).content), encoding_errors="replace")
        hist.append(d[d["Region"] == "U.S. total"])
    write_csv(pd.concat(hist), "ers_costs_returns",
              "USDA ERS, Commodity Costs and Returns, corn and soybeans, U.S. total")
    url = link(html, r'href="([^"]*cost-of-production-forecasts[^"]*\.csv[^"]*)"', CAR_PAGE)
    f = pd.read_csv(io.BytesIO(get(url).content), encoding_errors="replace")
    f = f[f["Commodity"].isin(["Corn", "Soybeans"]) & (f["Region"] == "U.S. total")]
    write_csv(f, "ers_cost_forecasts", "USDA ERS, Cost-of-production forecasts for major U.S. field crops")


def farm_income():
    html = get(FIW_PAGE).text
    url = link(html, r'href="([^"]*/media/\d+/[^"]*release\.zip[^"]*)"', FIW_PAGE)
    z = zipfile.ZipFile(io.BytesIO(get(url, timeout=300).content))
    name = next(n for n in z.namelist() if n.lower().endswith(".csv") and "wealth" in n.lower())
    d = pd.read_csv(z.open(name), low_memory=False, encoding_errors="replace")
    cols = {c.lower(): c for c in d.columns}
    var, state = cols["variabledescriptiontotal"], cols["state"]
    year, amt = cols["year"], cols["amount"]
    d = d[(d[state] == "US") & d[var].isin(FIW_VARIABLES)]
    if d.empty:
        raise SystemExit("ERS farm income: none of the expected variables found")
    out = d[[var, year, amt]].rename(columns={var: "variable", year: "year", amt: "thousand_usd"})
    write_csv(out.sort_values(["variable", "year"]), "ers_farm_income",
              "USDA ERS, Farm Income and Wealth Statistics, U.S. totals")


def main():
    failed = False
    for fn in (costs_and_returns, farm_income):
        try:
            fn()
        except Exception as e:
            print(f"::warning::ERS {fn.__name__} failed: {e}")
            failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
