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

# Chart name -> ERS variable names it may appear under (lower case), first match wins.
FIW_VARIABLES = {
    "Net farm income": ["net farm income"],
    "Net cash farm income": ["net cash farm income", "net cash income"],
    "Government payments": ["value of government payments, total", "direct government payments", "direct government farm program payments",
                                   "government payments, total", "total direct government payments"],
}


def link(html: str, pattern: str, page: str) -> str:
    m = re.search(pattern, html)
    if not m:
        raise RuntimeError(f"link {pattern!r} not found on {page}; the page layout may have changed")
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


def zip_csvs(blob, prefix=""):
    """Every CSV in a ZIP, opening ZIPs nested inside it (ERS ships the CSV inside an inner ZIP)."""
    z = zipfile.ZipFile(io.BytesIO(blob))
    for n in z.namelist():
        if n.lower().endswith(".zip"):
            yield from zip_csvs(z.read(n), prefix + n + "/")
        elif n.lower().endswith(".csv"):
            yield prefix + n, z.read(n)


def farm_income():
    html = get(FIW_PAGE).text
    url = link(html, r'href="([^"]*/media/\d+/[^"]*release\.zip[^"]*)"', FIW_PAGE)
    d = None
    for name, raw in zip_csvs(get(url, timeout=300).content):
        head = pd.read_csv(io.BytesIO(raw), nrows=5, encoding_errors="replace")
        print(f"ERS farm income ZIP: {name} columns {list(head.columns)[:12]}")
        if "variabledescriptiontotal" in {c.lower() for c in head.columns} and d is None:
            d = pd.read_csv(io.BytesIO(raw), low_memory=False, encoding_errors="replace")
    if d is None:
        raise RuntimeError("ERS farm income: no CSV with a VariableDescriptionTotal column in the release ZIP")
    cols = {c.lower(): c for c in d.columns}
    var, state = cols["variabledescriptiontotal"], cols["state"]
    year, amt = cols["year"], cols["amount"]
    d[var] = d[var].astype(str).str.strip()
    d = d[d[state].astype(str).str.strip() == "US"]
    print("ERS farm income: U.S. variables:",
          sorted(v for v in d[var].unique() if not v.lower().startswith(("average", "median"))
                 and any(w in v.lower() for w in ("net farm", "net cash", "government"))))
    low = d[var].str.lower()
    d = d.assign(**{var: low.map({c: name for name, cands in FIW_VARIABLES.items() for c in cands})}).dropna(subset=[var])
    if d.empty:
        raise RuntimeError(f"ERS farm income: none of {list(FIW_VARIABLES)} found for US")
    out = d[[var, year, amt]].rename(columns={var: "variable", year: "year", amt: "thousand_usd"})
    write_csv(out.sort_values(["variable", "year"]), "ers_farm_income",
              "USDA ERS, Farm Income and Wealth Statistics, U.S. totals")


def main():
    failed = False
    for fn in (costs_and_returns, farm_income):
        try:
            fn()
        except Exception as e:
            print(f"::warning::ERS {fn.__name__} failed: {e!r}")
            failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
