"""U.S. Energy Information Administration (EIA) API v2: biofuel feedstocks and ethanol output.

API docs: https://www.eia.gov/opendata/  (free key)
Secret:   EIA_API_KEY (optional: without it this script skips and the other charts still build)
Series:
  Monthly Biofuels Capacity and Feedstocks Update, feedstocks consumed for biofuel production
  (million pounds), released at the end of each month for the month two months earlier:
    soybean oil, corn oil, canola oil, tallow, yellow grease (includes used cooking oil)
  Weekly Petroleum Status Report, fuel ethanol production (thousand barrels per day),
  Wednesdays 10:30 AM ET.
  Gasoline and Diesel Fuel Update, U.S. average retail price of on-highway No. 2 diesel (dollars per
  gallon, taxes included), price as of each Monday, published Monday afternoon.
"""
from __future__ import annotations

import pandas as pd

from common import get, optional_env, write_csv

API = "https://api.eia.gov/v2/seriesid/"

FEEDSTOCKS = {
    "Soybean oil": "PET.M_EPOOBDSO_YIFBP_NUS_MMLB.M",
    "Corn oil": "PET.M_EPOOBDCNO_YIFBP_NUS_MMLB.M",
    "Canola oil": "PET.M_EPOOBDCO_YIFBP_NUS_MMLB.M",
    "Tallow": "PET.M_EPOOBDFSTL_YIFBP_NUS_MMLB.M",
    "Yellow grease (incl. used cooking oil)": "PET.M_EPOOBDFSYG_YIFBP_NUS_MMLB.M",
    "Soybean oil, biodiesel plants": "PET.M_EPOOBDSOD_YIFBP_NUS_MMLB.M",
    "Soybean oil, renewable diesel plants": "PET.M_EPOOBDSOR_YIFBP_NUS_MMLB.M",
}
ETHANOL = "PET.W_EPOOXE_YOP_NUS_MBBLD.W"
ETHANOL_M = "PET.M_EPOOXE_YOP_NUS_1.M"  # monthly, thousand barrels; reaches back past the weekly series (June 2010)
DIESEL = "PET.EMD_EPD2D_PTE_NUS_DPG.W"


def series(key: str, sid: str) -> pd.DataFrame:
    """All observations of one EIA series as (period, value). The v2 API pages at 5,000 rows."""
    rows, offset = [], 0
    while True:
        js = get(API + sid, params={"api_key": key, "offset": offset, "length": 5000}).json()
        data = js.get("response", {}).get("data", [])
        rows += data
        if len(data) < 5000:
            break
        offset += 5000
    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError(f"EIA {sid}: no data returned")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    return df[["period", "value"]]


def main():
    key = optional_env("EIA_API_KEY", "the biofuel feedstock and ethanol charts")
    if not key:
        return
    parts = []
    for name, sid in FEEDSTOCKS.items():
        try:
            parts.append(series(key, sid).assign(feedstock=name, series_id=sid))
        except Exception as e:
            print(f"::warning::EIA {name} ({sid}) failed: {e}")
    if parts:
        df = pd.concat(parts).rename(columns={"value": "million_lb"}).sort_values(["feedstock", "period"])
        write_csv(df, "eia_biofuel_feedstocks",
                  "U.S. EIA, Monthly Biofuels Capacity and Feedstocks Update, feedstocks consumed")
    eth = series(key, ETHANOL).rename(columns={"period": "week_ending", "value": "thousand_bbl_per_day"})
    write_csv(eth.sort_values("week_ending"), "eia_weekly_ethanol",
              "U.S. EIA, Weekly Petroleum Status Report, fuel ethanol production")
    try:
        ethm = series(key, ETHANOL_M).rename(columns={"value": "thousand_bbl"})
        days = pd.to_datetime(ethm["period"]).dt.days_in_month
        ethm["thousand_bbl_per_day"] = (ethm["thousand_bbl"] / days).round(1)
        print(f"EIA monthly ethanol: {ethm['period'].min()} to {ethm['period'].max()}, {len(ethm)} months")
        write_csv(ethm.sort_values("period"), "eia_monthly_ethanol",
                  "U.S. EIA, Petroleum Supply Monthly, fuel ethanol production (monthly)")
    except Exception as e:
        print(f"::warning::EIA monthly ethanol ({ETHANOL_M}) failed: {e}")
    try:
        dsl = series(key, DIESEL).rename(columns={"period": "week_of", "value": "usd_per_gal"})
        write_csv(dsl.dropna().sort_values("week_of"), "eia_weekly_diesel",
                  "U.S. EIA, Gasoline and Diesel Fuel Update, U.S. retail on-highway diesel price")
    except Exception as e:
        print(f"::warning::EIA diesel ({DIESEL}) failed: {e}")


if __name__ == "__main__":
    main()
