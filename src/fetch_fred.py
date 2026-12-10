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
    write_csv(d.dropna(), "fred_prime_rate", "Federal Reserve Board H.15 via FRED, MPRIME", release=updated())


def updated():
    """The 'Updated' stamp on the FRED series page (date only; FRED prints it in Central time)."""
    import re
    try:
        html = get("https://fred.stlouisfed.org/series/MPRIME").text
    except Exception as e:
        print(f"FRED series page: {e}")
        return None
    m = re.search(r"Updated:?\s*(?:<[^>]*>\s*)*([A-Z][a-z]{2} \d{1,2}, \d{4})", html)
    if not m:
        print("FRED series page: no 'Updated' stamp found")
        return None
    t = pd.to_datetime(m.group(1), errors="coerce")
    return None if pd.isna(t) else {"when": t.date().isoformat(), "basis": "'Updated' date on the FRED series page"}


if __name__ == "__main__":
    main()
