"""USDA AMS Federal Grain Inspection Service (FGIS): export inspections, certificate-level.

Files:   https://fgisonline.ams.usda.gov/ExportGrainReport/CY{YEAR}.csv  (no key)
Release: Mondays 11 AM ET (Tuesday after a holiday); the current-year file is replaced.
Aggregated here to weekly totals (week ending Thursday) by grain, in million bushels.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd

from common import DATA, get, write_csv
from freshness import header_time

LAST_MODIFIED = []  # the yearly files' Last-Modified stamps, read as the posting time

URL = "https://fgisonline.ams.usda.gov/ExportGrainReport/CY{year}.csv"
FIRST_CY = 2010
BU_PER_MT = {"CORN": 39.3679, "SOYBEANS": 36.7437}


def load_year(y: int) -> pd.DataFrame:
    r = get(URL.format(year=y))
    raw = r.content
    if header_time(r):
        LAST_MODIFIED.append(header_time(r))
    df = pd.read_csv(io.BytesIO(raw), low_memory=False, encoding_errors="replace")
    df.columns = [c.strip() for c in df.columns]
    # Column names have shifted over the years; find them by content, verify on first run.
    date_col = next(c for c in df.columns if c.lower() in ("thursday", "week ending", "date"))
    grain_col = next(c for c in df.columns if c.lower() in ("grain", "type grain"))
    mt_col = next((c for c in df.columns if "metric" in c.lower()), None)
    lb_col = next((c for c in df.columns if "pounds" in c.lower()), None)
    dest_col = next((c for c in df.columns if "destination" in c.lower()), None)
    out = pd.DataFrame({
        "week_ending": pd.to_datetime(df[date_col].astype(str), errors="coerce", format="mixed"),
        "grain": df[grain_col].astype(str).str.upper().str.strip(),
        "destination": df[dest_col] if dest_col else None,
    })
    if mt_col:
        out["mt"] = pd.to_numeric(df[mt_col], errors="coerce")
    else:
        out["mt"] = pd.to_numeric(df[lb_col], errors="coerce") / 2204.62
    out = out[out["grain"].isin(BU_PER_MT)]
    return out


def main():
    out = DATA / "fgis_weekly_inspections.csv"
    old = pd.read_csv(out, parse_dates=["week_ending"]) if out.exists() else pd.DataFrame()
    this = date.today().year
    years = range(FIRST_CY, this + 1) if old.empty else range(this - 1, this + 1)
    frames = [load_year(y) for y in years]
    df = pd.concat(frames).dropna(subset=["week_ending"])
    wk = df.groupby(["grain", "week_ending"], as_index=False)["mt"].sum()
    wk["mbu"] = wk.apply(lambda r: r["mt"] * BU_PER_MT[r["grain"]] / 1e6, axis=1)
    if not old.empty:
        old = old[old["week_ending"].dt.year < min(years)]
        wk = pd.concat([old, wk])
    write_csv(wk.sort_values(["grain", "week_ending"]), "fgis_weekly_inspections",
              "USDA AMS FGIS, Export Grain Inspections (yearly certificate files)",
              release={"when": max(LAST_MODIFIED), "basis": "FGIS data file's Last-Modified time stamp"}
              if LAST_MODIFIED else None)


if __name__ == "__main__":
    main()
