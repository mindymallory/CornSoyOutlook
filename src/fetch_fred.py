"""Federal Reserve Bank of St. Louis, FRED: bank prime loan rate (no key; graph CSV export).

Series:  MPRIME, Bank Prime Loan Rate, monthly, percent (Federal Reserve H.15)
Page:    https://fred.stlouisfed.org/series/MPRIME
Release: monthly, early in the following month.
"""
from __future__ import annotations

import io

import pandas as pd

from common import get, write_csv


def main():
    r = get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": "MPRIME"})
    d = pd.read_csv(io.StringIO(r.text))
    d.columns = ["date", "prime_rate_pct"]
    d["prime_rate_pct"] = pd.to_numeric(d["prime_rate_pct"], errors="coerce")
    write_csv(d.dropna(), "fred_prime_rate", "Federal Reserve Board H.15 via FRED, MPRIME")


if __name__ == "__main__":
    main()
