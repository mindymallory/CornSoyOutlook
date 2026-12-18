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
from freshness import header_time, page_updated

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
    hist, stamps = [], []
    for crop in ("corn", "soybeans"):
        url = link(html, rf'href="([^"]*/media/\d+/{crop}\.csv[^"]*)"', CAR_PAGE)
        resp = get(url)
        stamps.append(header_time(resp))
        d = pd.read_csv(io.BytesIO(resp.content), encoding_errors="replace")
        hist.append(d[d["Region"] == "U.S. total"])
    write_csv(pd.concat(hist), "ers_costs_returns",
              "USDA ERS, Commodity Costs and Returns, corn and soybeans, U.S. total",
              release=file_or_page(stamps, html))
    url = link(html, r'href="([^"]*cost-of-production-forecasts[^"]*\.csv[^"]*)"', CAR_PAGE)
    resp = get(url)
    f = pd.read_csv(io.BytesIO(resp.content), encoding_errors="replace")
    f = f[f["Commodity"].isin(["Corn", "Soybeans"]) & (f["Region"] == "U.S. total")]
    write_csv(f, "ers_cost_forecasts", "USDA ERS, Cost-of-production forecasts for major U.S. field crops",
              release=file_or_page([header_time(resp)], html))
    # Wheat, in its own file so the corn and soybean charts are unchanged: operating costs for the
    # acreage model's expected-returns version.
    try:
        allf = pd.read_csv(io.BytesIO(resp.content), encoding_errors="replace")
        wf = allf[allf["Commodity"].astype(str).str.strip().str.lower().eq("wheat") & (allf["Region"] == "U.S. total")]
        wurl = link(html, r'href="([^"]*/media/\d+/wheat\.csv[^"]*)"', CAR_PAGE)
        wresp = get(wurl)
        wh = pd.read_csv(io.BytesIO(wresp.content), encoding_errors="replace")
        wh = wh[wh["Region"] == "U.S. total"]
        print(f"ERS wheat: history years {wh['Year'].min()} to {wh['Year'].max()}, forecast rows {len(wf)}")
        write_csv(pd.concat([wh.assign(source="history"), wf.assign(source="forecast")]), "ers_wheat_costs",
                  "USDA ERS, Commodity Costs and Returns and cost forecasts, wheat, U.S. total",
                  release=file_or_page([header_time(wresp)], html))
    except Exception as e:
        print(f"::warning::ERS wheat costs: {e}")


def file_or_page(stamps, html):
    """History and forecasts share one page but update on different days, so each file's own
    Last-Modified stamp comes first and the page's 'Last updated' date is the fallback."""
    stamps = [t for t in stamps if t]
    if stamps:
        return {"when": max(stamps), "basis": "data file's Last-Modified time stamp"}
    d = page_updated(html)
    return {"when": d, "basis": "'Last updated' date on the ERS data page"} if d else None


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
    d, fname = None, ""
    for name, raw in zip_csvs(get(url, timeout=300).content):
        head = pd.read_csv(io.BytesIO(raw), nrows=5, encoding_errors="replace")
        print(f"ERS farm income ZIP: {name} columns {list(head.columns)[:12]}")
        if "variabledescriptiontotal" in {c.lower() for c in head.columns} and d is None:
            d = pd.read_csv(io.BytesIO(raw), low_memory=False, encoding_errors="replace")
            fname = name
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
    rel = None
    print("ERS farm income PublicationDate values:",
          sorted(d[cols["publicationdate"]].astype(str).unique())[:5] if "publicationdate" in cols else "no such column")
    if "publicationdate" in cols:
        pub = pd.to_datetime(d[cols["publicationdate"]], errors="coerce", format="mixed").dropna()
        if not pub.empty:
            rel = {"when": pub.max().date().isoformat(), "basis": "PublicationDate in the ERS release file"}
    m = re.search(r"([A-Z][a-z]+)-(\d{1,2})-(\d{4})-release", fname)
    if rel is None and m:  # ERS names the file for its release day, e.g. December-2-2026-release.csv
        t = pd.to_datetime(" ".join(m.groups()), format="%B %d %Y", errors="coerce")
        if not pd.isna(t):
            rel = {"when": t.date().isoformat(), "basis": "release date in the ERS file name"}
    if rel is None and page_updated(html):
        rel = {"when": page_updated(html), "basis": "'Last updated' date on the ERS data page"}
    write_csv(out.sort_values(["variable", "year"]), "ers_farm_income",
              "USDA ERS, Farm Income and Wealth Statistics, U.S. totals", release=rel)


CRP_PAGES = ["https://www.fsa.usda.gov/resources/programs/conservation-reserve-program/statistics",
             "https://www.fsa.usda.gov/programs-and-services/conservation-programs/reports-and-statistics/conservation-reserve-program-statistics/index"]


def crp():
    """FSA Conservation Reserve Program: national enrolled acres by fiscal year (research input for the
    acreage models; not shown on the site). The workbook link changes each year, so read the page."""
    html, page = None, None
    for u in CRP_PAGES:
        try:
            html, page = get(u).text, u
            break
        except Exception as e:
            print(f"CRP page {u}: {e}")
    if html is None:
        raise RuntimeError("no CRP statistics page answered")
    links = sorted(set(re.findall(r'href="([^"]+\.xlsx[^"]*)"', html)))
    print("CRP workbook links:", [l for l in links][:40])
    pick = [l for l in links if re.search(r"(?i)enroll", l) and re.search(r"(?i)state|histor|1986", l)] or \
           [l for l in links if re.search(r"(?i)enroll", l)]
    if not pick:
        raise RuntimeError("no CRP enrollment workbook link on " + page)
    url = pick[0].replace("&amp;", "&")
    if url.startswith("/"):
        url = "https://www.fsa.usda.gov" + url
    x = pd.read_excel(io.BytesIO(get(url).content), sheet_name=None, header=None)
    for name, sh in x.items():
        print(f"CRP sheet {name!r}: {sh.shape}; first rows:\n{sh.head(6).to_string()[:1500]}")
        hdr = next((i for i in range(min(15, len(sh))) if sum(str(v).strip().isdigit() and 1980 < int(str(v).strip()) < 2100
                                                              for v in sh.iloc[i] if str(v).strip().isdigit()) >= 10), None)
        if hdr is None:
            continue
        yrs = {j: int(str(v).strip()) for j, v in enumerate(sh.iloc[hdr]) if str(v).strip().isdigit()}
        tot = sh[sh.iloc[:, 0].astype(str).str.strip().str.upper().str.match(r"^(U\.?\s?S\.?|TOTAL|UNITED STATES|NATIONAL)")]
        if tot.empty:
            continue
        r = tot.iloc[0]
        out = pd.DataFrame([(y, pd.to_numeric(r.iloc[j], errors="coerce")) for j, y in yrs.items()],
                           columns=["fiscal_year", "acres"]).dropna()
        if len(out) >= 10:
            out["sheet"], out["source_url"] = name, url
            write_csv(out, "fsa_crp_enrollment", "USDA FSA, Conservation Reserve Program enrollment by fiscal year")
            return
    raise RuntimeError("CRP workbook parsed, but no national row by year found")


def main():
    failed = False
    for fn in (costs_and_returns, farm_income):
        try:
            fn()
        except Exception as e:
            print(f"::warning::ERS {fn.__name__} failed: {e!r}")
            failed = True
    try:
        crp()
    except Exception as e:
        print(f"::warning::FSA CRP enrollment failed: {e!r}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
