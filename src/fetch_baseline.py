"""USDA Agricultural Baseline Projections: planted acres of corn, soybeans and wheat by vintage.

Page:    https://www.ers.usda.gov/data-products/agricultural-baseline-database
Files:   one ZIP per baseline ("projections to 2036" = the 10-year baseline whose first projected
         planting year is 2027). The newest is the early release (November); older ones are the full
         release (February). A vintage "to V" projects the crop planted in V - 9.
Output:  data/usda_baseline_planted.csv: vintage, crop, year, value (million acres), attribute, file.
         Every year in each vintage is kept; the acreage table reads the row where year = vintage - 9.
The file layout is read defensively: column names and the first rows of each file are logged.
"""
from __future__ import annotations

import io
import re
import zipfile

import pandas as pd

from common import get, write_csv
from freshness import header_time, page_updated

BASE = "https://www.ers.usda.gov"
PAGE = BASE + "/data-products/agricultural-baseline-database"
CROPS = {"corn": "CORN", "soybeans": "SOYBEANS", "soybean": "SOYBEANS", "wheat": "WHEAT"}
FIRST_VINTAGE = 2012


def members(blob, prefix=""):
    z = zipfile.ZipFile(io.BytesIO(blob))
    for n in z.namelist():
        low = n.lower()
        if low.endswith(".zip"):
            yield from members(z.read(n), prefix + n + "/")
        elif low.endswith((".csv", ".xlsx", ".xls")):
            yield prefix + n, z.read(n)


def frames(name, raw):
    if name.lower().endswith(".csv"):
        yield name, pd.read_csv(io.BytesIO(raw), encoding_errors="replace", low_memory=False)
    else:
        for sheet, d in pd.read_excel(io.BytesIO(raw), sheet_name=None).items():
            yield f"{name}[{sheet}]", d


def _pick(cols, *words):
    for w in words:  # an exact column name wins over a partial match ("year" before "year_type")
        for c in cols:
            if c.strip().lower() == w:
                return c
    for w in words:
        for c in cols:
            if w in c.lower():
                return c
    return None


def long_rows(fname, d):
    """Rows of a long table (commodity, attribute, year, value) that give planted area of a crop."""
    com = _pick(d.columns, "commodity")
    att = _pick(d.columns, "attribute", "variable", "description", "item")
    yr = _pick(d.columns, "marketyear", "market_year", "year")
    val = _pick(d.columns, "value", "amount")
    if not all((com, att, yr, val)):
        return None
    c = d[com].astype(str).str.strip().str.lower()
    a = d[att].astype(str).str.lower()
    keep = c.isin(CROPS) & a.str.contains("planted")
    if c.isin(CROPS).any() and fname.lower().endswith(".csv"):
        print(f"  {fname}: attributes for corn: {sorted(a[c == 'corn'].unique())[:25]}")
        print(f"  {fname}: years {sorted(d[yr].astype(str).unique())[:4]} ...")
    if not keep.any():
        return None
    unit = _pick(d.columns, "unit")
    out = pd.DataFrame({
        "crop": c[keep].map(CROPS),
        "year": d.loc[keep, yr].astype(str).str.extract(r"(\d{4})")[0],
        "value": pd.to_numeric(d.loc[keep, val], errors="coerce"),
        "attribute": d.loc[keep, att].astype(str),
        "unit": d.loc[keep, unit].astype(str) if unit else "",
        "file": fname,
    })
    return out.dropna(subset=["year", "value"])


def main():
    html = get(PAGE).text
    links = {}
    for url, v in re.findall(r'href="([^"]*/media/\d+/usda-agricultural-baseline-projections-to-(\d{4})\.zip[^"]*)"', html):
        v = int(v)
        if v >= FIRST_VINTAGE and v not in links:
            links[v] = (BASE + url if url.startswith("/") else url).replace("&amp;", "&")
    if not links:
        raise RuntimeError(f"no baseline ZIP links on {PAGE}; the page layout may have changed")
    newest = max(links)
    rows, stamp = [], None
    for v in sorted(links, reverse=True):
        try:
            resp = get(links[v])
        except Exception as e:
            print(f"::warning::baseline to {v}: {e}")
            continue
        if v == newest:
            stamp = header_time(resp)
        found = 0
        for name, raw in members(resp.content):
            try:
                for fname, d in frames(name, raw):
                    if v == newest or found == 0:
                        print(f"baseline to {v}: {fname} {d.shape} columns {list(d.columns)[:12]}")
                    r = long_rows(fname, d)
                    if r is not None and len(r):
                        rows.append(r.assign(vintage=v))
                        found += len(r)
            except Exception as e:
                print(f"::warning::baseline to {v}: {name}: {e!r}")
        print(f"baseline to {v}: {found} planted-area rows")
    if not rows:
        raise RuntimeError("no planted-area rows found in any baseline file; see the logged layouts")
    df = pd.concat(rows)
    df["year"] = df.year.astype(int)
    print(df[df.vintage == newest].groupby(["crop", "attribute", "unit"]).year.agg(["min", "max", "count"]).to_string())
    df = df.drop_duplicates(["vintage", "crop", "year", "attribute"], keep="first")
    d = page_updated(html)
    release = ({"when": stamp, "basis": "data file's Last-Modified time stamp"} if stamp else
               {"when": d, "basis": "'Updated' date on the ERS data page"} if d else None)
    write_csv(df[["vintage", "crop", "year", "value", "attribute", "unit", "file"]].sort_values(["vintage", "crop", "year"]),
              "usda_baseline_planted", "USDA Agricultural Baseline Projections (ERS baseline database), planted area",
              release=release)


if __name__ == "__main__":
    main()
