"""USDA WASDE report (no key): the U.S. corn and soybean supply and use tables as published.

  Source:  the report's XML file in USDA's ESMIS archive (Cornell/National Agricultural Library),
           https://esmis.nal.usda.gov/publication/world-agricultural-supply-and-demand-estimates
           File: release-files/<id>/wasdeMMYY.xml (a corrected release may carry v2).
  Release: noon ET on the dates in config/release_calendar.yml; ESMIS posts the files at release.

USDA's own www.usda.gov file server refuses GitHub's runners, so the XML comes from ESMIS. The XML
is a report-layout tree: <srNN> sub-reports, each a <Report sub_report_title=...> holding matrix
groups for commodity, market year (e.g. "2026/27 (Proj.) "), forecast month ("Oct"/"Nov" for the
projected year), and row attribute, down to <Cell cell_value1="..."/>. The walk below collects
every cell with the attributes of all its ancestors, so it does not depend on the nesting depth.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

import pandas as pd

from common import DATA, get, write_csv

PAGE = "https://esmis.nal.usda.gov/publication/world-agricultural-supply-and-demand-estimates"
TABLES = {  # sub_report_title starts with -> commodity kept from that table
    "u.s. feed grain": "corn",  # "U.S. Feed Grain and Corn Supply and Use"
    "u.s. soybeans and products": "soybeans",
    "u.s. wheat supply and use": "wheat",  # planted area for the acreage-forecast table
}


def latest_xml_urls(n: int = 2) -> list[str]:
    html = get(PAGE).text
    found = {}
    for m in re.finditer(r'href="([^"]*release-files/\d+/wasde(\d{2})(\d{2})(?:v(\d+))?\.xml)"', html, re.I):
        url, mm, yy, v = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4) or 1)
        if url.startswith("/"):
            url = "https://esmis.nal.usda.gov" + url
        key = (yy, mm)
        if key not in found or v >= found[key][1]:
            found[key] = (url, v)
    if not found:
        raise RuntimeError("no wasdeMMYY.xml link on the ESMIS WASDE page")
    return [found[k][0] for k in sorted(found)[-n:]]


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\r", " ").replace("\n", " ")).strip()


def cells(root) -> list[dict]:
    out = []

    def walk(el, ctx):
        here = dict(ctx)
        for k, v in el.attrib.items():
            if k.startswith("cell_value") or v == "filler":
                continue
            here[re.sub(r"\d+$", "", k)] = v
        if el.tag.startswith("sr") and el.tag[2:].isdigit():
            here["sr"] = el.tag
        for k, v in el.attrib.items():
            if k.startswith("cell_value"):
                out.append({**here, "value_raw": v})
        for ch in el:
            walk(ch, here)

    walk(root, {})
    return out


def parse(xml_bytes: bytes) -> pd.DataFrame:
    root = ET.parse(io.BytesIO(xml_bytes)).getroot()
    d = pd.DataFrame(cells(root))
    if d.empty:
        raise RuntimeError("no cells in the XML")
    d = d.reset_index(names="order")
    for c in ("sub_report_title", "commodity", "market_year", "forecast_month", "attribute"):
        if c not in d:
            d[c] = ""
        d[c] = d[c].fillna("").map(clean)
    titles = sorted(t for t in d["sub_report_title"].unique() if t.lower().startswith("u.s."))
    print("WASDE U.S. tables in the report:", titles)
    # The wheat page's title differs between reports; log every wheat table to find planted area.
    print("WASDE wheat tables:", sorted(t for t in d["sub_report_title"].unique() if "wheat" in t.lower()))
    keep = []
    for start, crop in TABLES.items():
        t = d[d["sub_report_title"].str.lower().str.startswith(start)]
        if t.empty and crop == "wheat":  # e.g. "Wheat Supply and Use" without the "U.S." prefix
            t = d[d["sub_report_title"].str.lower().str.contains("wheat supply and use")
                  & ~d["sub_report_title"].str.lower().str.contains("class|world", regex=True)]
        if t.empty:
            print(f"::warning::WASDE: no table titled '{start}'")
            continue
        print(f"WASDE '{start}': commodities {sorted(t['commodity'].unique())}; other fields "
              f"{sorted(set(t.columns) - {'order', 'value_raw'})}")
        keep.append(t.assign(crop=crop.title()))
    if not keep:
        raise RuntimeError("WASDE: U.S. corn and soybean tables not found")
    u = pd.concat(keep)
    u["value"] = pd.to_numeric(u["value_raw"].str.replace(",", "").str.strip(), errors="coerce")
    u["MarketYear"] = u["market_year"].str.extract(r"(\d{4}/\d{2})")[0]
    u["ProjEstFlag"] = u["market_year"].str.extract(r"(Est|Proj)", flags=re.I)[0].fillna("").map(
        lambda f: f.title() + "." if f else "")
    cols = ["Report_Month", "sr", "sub_report_title", "sub_report_subtitle", "crop", "Name", "Textbox",
            "commodity", "commodity_header", "region", "region_header", "attribute_group", "m2_unit_descr",
            "attribute", "market_year", "MarketYear", "ProjEstFlag", "forecast_month", "value", "order"]
    for c in cols:
        if c not in u:
            u[c] = ""
    u = u[cols].dropna(subset=["MarketYear"])
    for crop, g in u.groupby("crop"):
        print(f"WASDE {crop} rows:", list(dict.fromkeys(g.sort_values('order')['attribute'])))
        print(f"WASDE {crop} years/months:", sorted(set(zip(g.MarketYear, g.ProjEstFlag, g.forecast_month))))
    return u


def main():
    frames = []
    for url in latest_xml_urls(2):
        frames.append(parse(get(url, timeout=180).content).assign(source_file=url.rsplit("/", 1)[-1]))
    new = pd.concat(frames)
    path = DATA / "wasde_us_balance.csv"
    if path.exists():
        old = pd.read_csv(path, dtype=str)
        if "Report_Month" in old and "source_file" in old:
            old = old[~old["Report_Month"].isin(new["Report_Month"].unique())]
            new = pd.concat([old, new.astype(str)])
    write_csv(new, "wasde_us_balance", "USDA WASDE report (XML via ESMIS), U.S. corn and soybean supply and use")


if __name__ == "__main__":
    main()
