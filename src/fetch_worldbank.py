"""World Bank Commodity Price Data (the "Pink Sheet"): monthly world fertilizer prices.

Page:     https://www.worldbank.org/en/research/commodity-markets  (no key)
File:     CMO-Historical-Data-Monthly.xlsx, sheet "Monthly Prices", nominal US$ per metric ton.
Series:   Urea (Middle East), DAP (US Gulf; Morocco in older years), TSP, potassium chloride
          (Canada / Vancouver), phosphate rock; the sheet's own column names are printed to the log.
Release:  the Pink Sheet comes out in the first days of each month with the prior month's average.
Why here: AMS's Illinois retail fertilizer report has prices in its API only from April 2024, so
          this series covers 2019 to now, including the 2022 run-up after Russia invaded Ukraine.
"""
from __future__ import annotations

import io
import re

import pandas as pd

from common import get, write_csv

PAGE = "https://www.worldbank.org/en/research/commodity-markets"
FALLBACK = ("https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/"
            "CMO-Historical-Data-Monthly.xlsx")
KEEP = {"urea": "Urea", "dap": "DAP", "tsp": "TSP", "potassium chloride": "Potassium chloride (potash)"}


def xlsx_url() -> str:
    try:
        html = get(PAGE).text
        m = re.findall(r"https?://[^\"' <>]+CMO-Historical-Data-Monthly\.xlsx", html)
        if m:
            return m[0]
        print("World Bank page: no monthly xlsx link found; using the known address")
    except Exception as e:
        print(f"World Bank page: {e}; using the known address")
    return FALLBACK


def main():
    url = xlsx_url()
    raw = pd.read_excel(io.BytesIO(get(url).content), sheet_name="Monthly Prices", header=None)
    hdr = next(i for i in range(min(15, len(raw))) if raw.iloc[i].astype(str).str.contains("Urea", case=False).any())
    names = [str(n).strip() if pd.notna(n) else "" for n in raw.iloc[hdr]]
    body = raw.iloc[hdr + 1:]
    body = body[body.iloc[:, 0].astype(str).str.match(r"^\d{4}M\d{2}$")]
    print("World Bank columns:", [n for n in names if n and n != "nan"])
    cols = {}
    for j, n in enumerate(names):
        low = re.sub(r"[^a-z ]", "", n.lower()).strip()
        for k, label in KEEP.items():
            if low.startswith(k) and label not in cols.values():
                cols[j] = label
    if not cols:
        raise SystemExit("World Bank: no fertilizer columns found")
    out = []
    for j, label in cols.items():
        v = pd.to_numeric(body.iloc[:, j], errors="coerce")
        out.append(pd.DataFrame({"month": body.iloc[:, 0].str.replace("M", "-"), "product": label,
                                 "usd_per_mt": v.round(2)}))
    df = pd.concat(out).dropna()
    df = df[df.month >= "2015-01"]
    write_csv(df, "worldbank_fertilizer", f"World Bank Commodity Price Data (Pink Sheet), {url.rsplit('/', 1)[-1]}")


if __name__ == "__main__":
    main()
