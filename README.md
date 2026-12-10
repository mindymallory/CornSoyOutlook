# Corn and soybean outlook: live charts

Charts from the PAER corn and soybean outlook (Mallory, PAER-2026-09), rebuilt on public USDA data
and refreshed by GitHub Actions on the USDA release schedule. GitHub Pages serves the site.

## Layout

| Path | What it does |
| --- | --- |
| `src/fetch_wasde.py` | WASDE report data CSVs: U.S. corn and soybean supply and use as published, kept month by month (no key) |
| `src/fetch_nass.py` | NASS Quick Stats: U.S. production, marketing-year average and monthly prices |
| `src/fetch_psd.py` | FAS PSD (WASDE balance sheets): Brazil, top exporters, world and ex-China stocks, U.S. use |
| `src/fetch_esr.py` | FAS Export Sales: weekly sales, shipments and commitments by destination |
| `src/fetch_fgis.py` | AMS FGIS export inspections (yearly certificate CSVs, no key) |
| `src/fetch_ers.py` | ERS Feed Grains and Oil Crops yearbooks (bulk CSVs, no key) |
| `src/fetch_ers_econ.py` | ERS Commodity Costs and Returns (history and forecasts) and Farm Income and Wealth Statistics (no key) |
| `src/fetch_eia.py` | EIA: biofuel feedstock use and weekly fuel ethanol production (`EIA_API_KEY`, optional) |
| `src/fetch_mmn.py` | AMS MyMarketNews: Illinois Production Cost Report (fertilizer) and Indiana Grain Bids (basis) (`MMN_API_KEY`, optional) |
| `src/fetch_fred.py` | Federal Reserve bank prime loan rate via FRED (no key) |
| `src/build_site.py` | Interactive charts, descriptions, citations and CSV downloads into `site/` |
| `config/release_calendar.yml` | 2026-2027 release dates and times |
| `.github/workflows/update-data.yml` | Scheduled fetch, commit of changed data, Pages deploy |
| `.github/workflows/keepalive.yml` | Monthly check that every source was checked in the last 10 days |

## Setup

1. Repository secrets (Settings > Secrets and variables > Actions):
   - `NASS_API_KEY`: free key from https://quickstats.nass.usda.gov/api
   - `FAS_API_KEY`: free key from https://apps.fas.usda.gov/opendatawebv2/#/signup (used for PSD and ESR)
   - `EIA_API_KEY` (optional): free key from https://www.eia.gov/opendata/register.php, emailed to you
   - `MMN_API_KEY` (optional): log in at https://mymarketnews.ams.usda.gov/user/login with a USDA eAuth
     account (Register there if you have none), click your name, then "Show API key"

   Without an optional key, that fetcher logs a warning and skips, and its charts show a placeholder.
2. Settings > Pages > Source: GitHub Actions.
3. Actions > "Update data and publish charts" > Run workflow. The first run pulls full history
   (PSD from 1976, ESR from 2010, FGIS from 2010); later runs re-pull only recent years.

## Schedule (UTC cron, after the Eastern-time release in both EST and EDT)

| Release | ET | Cron |
| --- | --- | --- |
| FAS Export Sales | Thu 8:30 AM (Fri in holiday weeks) | `0 14 * * 4,5` |
| FGIS export inspections | Mon 11 AM (Tue after holidays) | `15 17 * * 1,2` |
| WASDE, PSD, Crop Production, Grain Stocks, Acreage | noon | `40 17 * * 1-5` |
| NASS Agricultural Prices; ERS files; EIA (Wednesdays); grain bids | 3 PM | `30 21 * * 1-5` |

Each fetcher writes a CSV only when its content changed, so most runs commit nothing.

## Data freshness

Every chart and table opens with a box that says which week, month or report it shows, when the
source released it, when this site first picked it up, when it last checked, and the next
scheduled release (all U.S. Eastern). A summary table of every source sits at the top of the page.

- The vintage and release time come from the data itself (`src/freshness.py`): NASS `load_time`,
  the FAS Export Sales release list, the release month on PSD records, the WASDE report month and
  USDA's WASDE schedule, FGIS and ERS file time stamps or the ERS page's "Last updated" date, AMS
  `published_date`, and FRED's "Updated" date. When a source states none, the page says so.
- `data/manifest.json` keeps `latest_key` and `first_seen_utc` per file. `first_seen_utc` moves
  only when a new period arrives, so a rerun or a revision does not make old data look new.
- For weekly and monthly series, the box flags a release that USDA's schedule says came out
  before the last check but that the data does not show yet.

## Not yet verified

The prototype was written where the USDA hosts were not reachable, so no fetcher has run against a live
endpoint. Check on the first Actions run: ESR commodity codes (401 corn, 801 soybeans), PSD attribute
names ("Exports", "Ending Stocks", "Domestic Consumption", "FSI Consumption", "Crush"), FGIS column names,
and the ERS CSV links. For the newer sources: MyMarketNews report 3195 and 3463 field names (the
fetcher prints them), the NASS price-index and crush `short_desc` values, and the column names in the ERS
farm income ZIP. The site builder was tested on throwaway synthetic inputs only.
