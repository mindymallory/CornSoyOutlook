"""USDA ERS bulk files (no key).

Feed Grains Database, Yearbook Tables (all years, CSV): U.S. corn supply and disappearance
in bushels, including the food, alcohol and industrial (FAI) and ethanol split.
  Page:    https://www.ers.usda.gov/data-products/feed-grains-database/feed-grains-yearbook-tables
  Release: monthly, 1-2 business days after WASDE (next shown: 2026-12-11)
Oil Crops Yearbook, All Tables (CSV): soybean supply and disappearance, crush, oil and meal.
  Page:    https://www.ers.usda.gov/data-products/oil-crops-yearbook
  Release: annual, March (next shown: 2027-03-22). Between yearbooks, use PSD/WASDE for soybeans.

The media URLs carry a ?v= version tag that changes on each update, so the script reads the
landing page and follows the current CSV link instead of hard-coding it.
"""
from __future__ import annotations

import io
import re

import pandas as pd

from common import get, write_csv
from freshness import header_time, page_updated

PAGES = {
    "ers_feed_grains": ("https://www.ers.usda.gov/data-products/feed-grains-database/feed-grains-yearbook-tables",
                        r'href="([^"]*feed-grains-yearbook-tables-all-years\.csv[^"]*)"',
                        "USDA ERS, Feed Grains Database, Yearbook Tables (all years)"),
    "ers_oil_crops": ("https://www.ers.usda.gov/data-products/oil-crops-yearbook",
                      r'href="([^"]*all-tables-oil-crops-yearbook\.csv[^"]*)"',
                      "USDA ERS, Oil Crops Yearbook, All Tables"),
}


def main():
    for name, (page, pattern, source) in PAGES.items():
        html = get(page).text
        m = re.search(pattern, html)
        if not m:
            raise SystemExit(f"{name}: CSV link not found on {page}; the page layout may have changed")
        url = m.group(1).replace("&amp;", "&")
        if url.startswith("/"):
            url = "https://www.ers.usda.gov" + url
        resp = get(url)
        df = pd.read_csv(io.BytesIO(resp.content), low_memory=False, encoding_errors="replace")
        if name == "ers_feed_grains":
            # keep corn only; the file also has sorghum, barley, oats and hay
            col = next(c for c in df.columns if "commodity" in c.lower())
            df = df[df[col].astype(str).str.contains("Corn", case=False)]
        write_csv(df, name, source, release=ers_release(html, resp))


def ers_release(html, resp):
    """The page's own 'Last updated' date; failing that, the file's Last-Modified stamp."""
    d = page_updated(html)
    if d:
        return {"when": d, "basis": "'Last updated' date on the ERS data page"}
    t = header_time(resp)
    return {"when": t, "basis": "data file's Last-Modified time stamp"} if t else None


if __name__ == "__main__":
    main()
