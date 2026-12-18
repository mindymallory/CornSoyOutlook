"""What vintage of data each file holds, when USDA released it, and when it is due next.

Every fetcher saves through common.write_csv, which calls describe() below. describe() reads the
newest observation out of the data itself (the latest week, month, report or year) and, where
the source states it, the release time of that observation:

  NASS Quick Stats   load_time on each record (time NASS loaded it into Quick Stats)
  FAS Export Sales   the API's own release list (/api/esr/datareleasedates)
  FAS PSD            the release month on each record, which USDA posts on that month's WASDE day
  WASDE              the report month, released at noon ET on the date in the USDA WASDE schedule
  FGIS               the data file's Last-Modified time stamp from the server
  ERS                the "Last updated" date on the data product page (farm income: the file's
                     PublicationDate column)
  AMS Market News    published_date on each report row
  FRED               the "Updated" stamp on the series page
  EIA                not stated by the API

The manifest keeps the vintage key and the time this site first saw it (first_seen_utc), so the
page can show when new data actually arrived, apart from when the workflow last ran.

next_release() reads config/release_calendar.yml. Weekly rules are turned into the next weekday
and marked as coming from the weekly schedule; anything the calendar does not date is shown as
the rule text, never as a guessed date.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ET = ZoneInfo("America/New_York")
CALENDAR = Path(__file__).resolve().parents[1] / "config" / "release_calendar.yml"

MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}

# dataset -> (what readers call it, release-calendar key)
META = {
    "esr_weekly_by_country": ("FAS Export Sales", "fas_export_sales"),
    "fgis_weekly_inspections": ("FGIS export inspections", "ams_fgis_export_inspections"),
    "psd_country_balance": ("FAS PSD (world supply and use)", "wasde"),
    "wasde_us_balance": ("WASDE report tables", "wasde"),
    "nass_us_production": ("NASS production (annual)", "nass_crop_production_annual"),
    "nass_us_planted_acres": ("NASS planted acres", "nass_crop_production_annual"),
    "nass_acreage_detail": ("NASS planted acres by estimate, wheat classes, yields", "nass_crop_production_annual"),
    "ers_wheat_costs": ("ERS wheat costs and returns", "ers_costs_returns"),
    "usda_baseline_planted": ("USDA Agricultural Baseline Projections, planted acres", None),
    "worldbank_fertilizer": ("World Bank Pink Sheet fertilizer prices", None),
    "barchart_nearby": ("Barchart nearby futures (corn, soybeans)", None),
    "barchart_july_futures": ("Barchart July futures (corn, soybeans)", None),
    "eia_weekly_diesel": ("EIA weekly U.S. retail diesel price", None),
    "barchart_newcrop_futures": ("Barchart new-crop futures (Nov soybeans, Dec corn)", None),
    "nass_us_mya_price": ("NASS marketing-year average price", "nass_agricultural_prices"),
    "nass_us_monthly_price": ("NASS monthly price received", "nass_agricultural_prices"),
    "nass_price_indexes": ("NASS prices paid and received indexes", "nass_agricultural_prices"),
    "nass_soybean_crush": ("NASS soybean crush (Fats and Oils)", "nass_fats_oils"),
    "nass_land_values": ("NASS land values and cash rents", "nass_land_values"),
    "ers_feed_grains": ("ERS Feed Grains Database", "ers_feed_grains_database"),
    "ers_oil_crops": ("ERS Oil Crops Yearbook", "ers_oil_crops_yearbook"),
    "ers_costs_returns": ("ERS costs and returns (history)", "ers_costs_returns"),
    "ers_cost_forecasts": ("ERS cost-of-production forecasts", "ers_cost_forecasts"),
    "ers_farm_income": ("ERS farm income", "ers_farm_income"),
    "eia_biofuel_feedstocks": ("EIA biofuel feedstocks", "eia_biofuel_feedstocks"),
    "eia_weekly_ethanol": ("EIA weekly ethanol production", "eia_weekly_ethanol"),
    "eia_monthly_ethanol": ("EIA monthly ethanol production", None),
    "mmn_illinois_production_cost": ("AMS Illinois production cost report", "mmn_3195"),
    "mmn_indiana_grain_bids": ("AMS Indiana grain bids", "mmn_3463"),
    "fred_prime_rate": ("Federal Reserve prime rate (H.15)", "fred_h15"),
}

WEEKDAY = {"mondays": 0, "tuesdays": 1, "wednesdays": 2, "thursdays": 3, "fridays": 4}


# ---------------------------------------------------------------- calendar

@lru_cache(None)
def calendar() -> dict:
    import yaml
    return yaml.safe_load(CALENDAR.read_text()) or {}


def _cal_times(key: str) -> list[datetime]:
    c = calendar().get(key) or {}
    hh, mm = (int(x) for x in str(c.get("time_et", "12:00")).split(":"))
    out = []
    for k, v in c.items():
        if isinstance(k, int) or (isinstance(k, str) and k.isdigit()):
            for d in v or []:
                d = d if isinstance(d, date) else date.fromisoformat(str(d))
                out.append(datetime.combine(d, time(hh, mm), ET))
    if c.get("next_update_shown"):
        d = c["next_update_shown"]
        d = d if isinstance(d, date) else date.fromisoformat(str(d))
        out.append(datetime.combine(d, time(hh, mm) if "time_et" in c else time(0, 0), ET))
    return sorted(out)


def wasde_release(year: int, month: int) -> datetime | None:
    """The scheduled WASDE release in a given month, from the USDA schedule in the calendar."""
    for t in _cal_times("wasde"):
        if t.year == year and t.month == month:
            return t
    return None


def next_release(key: str, after: datetime, *, after_release: bool = False) -> dict:
    """The first scheduled release after a time: {"when": datetime or None, "basis": text}.

    basis says where the date came from, so the page never shows a computed weekday as if
    USDA had dated it.
    """
    c = calendar().get(key) or {}
    dated = [t for t in _cal_times(key) if t > after]
    if dated:
        t = dated[0]
        timed = "time_et" in c
        return {"when": t, "timed": timed, "basis": "USDA release calendar" if not c.get("next_update_shown") or
                t.date() != _as_date(c["next_update_shown"]) else "next update date shown on the source's page"}
    rule = str(c.get("rule", ""))
    wd = next((WEEKDAY[w] for w in WEEKDAY if rule.lower().startswith(w)), None)
    if wd is not None:
        hh, mm = (int(x) for x in str(c.get("time_et", "12:00")).split(":"))
        a = after.astimezone(ET)
        d = a.date()
        while True:
            t = datetime.combine(d, time(hh, mm), ET)
            if d.weekday() == wd and t > a:
                return {"when": t, "timed": True, "basis": "weekly schedule; a federal holiday moves it a day"}
            d += timedelta(days=1)
    return {"when": None, "timed": False, "basis": rule or "not on our release calendar"}


def _as_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


# ---------------------------------------------------------------- latest observation

def _fmt_day(d) -> str:
    d = pd.Timestamp(d)
    return f"{d:%a} {d:%b} {d.day}, {d.year}"


def _month_key(y, m) -> tuple[int, int]:
    return int(y), (MONTHS.get(str(m).upper()[:3]) or int(m))


def _latest(name: str, df: pd.DataFrame):
    """(label, key, mask of rows that hold the latest observation) for one dataset."""
    cols = set(df.columns)
    if name == "esr_weekly_by_country":
        w = pd.to_datetime(df["weekEndingDate"])
        m = w.max()
        return f"week ending {_fmt_day(m)}", m.date().isoformat(), w == m
    if name == "fgis_weekly_inspections":
        w = pd.to_datetime(df["week_ending"])
        m = w.max()
        return f"week ending {_fmt_day(m)}", m.date().isoformat(), w == m
    if name == "eia_weekly_ethanol":
        w = pd.to_datetime(df["week_ending"])
        m = w.max()
        return f"week ending {_fmt_day(m)}", m.date().isoformat(), w == m
    if name == "eia_weekly_diesel":
        w = pd.to_datetime(df["week_of"])
        m = w.max()
        return f"price of Monday {_fmt_day(m)}", m.date().isoformat(), w == m
    if name == "wasde_us_balance":
        rm = pd.to_datetime(df["Report_Month"], format="%B %Y", errors="coerce")
        m = rm.max()
        return f"{m:%B %Y} WASDE", f"{m:%Y-%m}", rm == m
    if name in ("nass_us_monthly_price", "nass_soybean_crush"):
        k = [_month_key(y, mo) if str(mo).upper()[:3] in MONTHS else (0, 0) for y, mo in zip(df["year"], df["month"])]
        k = pd.Series(k, index=df.index)
        m = max(k)
        return f"{date(m[0], m[1], 1):%B %Y}", f"{m[0]}-{m[1]:02d}", k == m
    if name == "worldbank_fertilizer":
        p = pd.to_datetime(df["month"])
        m = p.max()
        return f"{m:%B %Y}", f"{m:%Y-%m}", p == m
    if name == "usda_baseline_planted":
        v = df["vintage"].astype(int)
        return f"projections to {v.max()} (first projected crop {v.max() - 9})", str(v.max()), v == v.max()
    if name in ("barchart_nearby", "barchart_july_futures"):
        d = pd.to_datetime(df["date"])
        m = d.max()
        return f"settle of {_fmt_day(m)}", m.date().isoformat(), d == m
    if name == "barchart_newcrop_futures":
        r = df.iloc[-1]
        lab = (f"{int(r['year'])} planting year, latest close {r['through']}" if r["window"] == "latest close"
               else f"{int(r['year'])} planting year, {r['window']} (through {r['through']})")
        return lab, str(r["through"]), df.index == df.index[-1]
    if name == "nass_us_planted_acres":
        y = df["year"].astype(int)
        return f"{y.max()} crop, {str(df.loc[y == y.max(), 'estimate'].iloc[0]).lower()}", str(y.max()), y == y.max()
    if name == "nass_us_production":
        y = df["year"].astype(int)
        return f"{y.max()} crop, latest NASS estimate", str(y.max()), y == y.max()
    if name == "nass_us_mya_price":
        y = df["year"].astype(int)
        return f"{y.max()}/{(y.max() + 1) % 100:02d} marketing year", str(y.max()), y == y.max()
    if name in ("nass_price_indexes", "nass_land_values"):
        y = df["year"].astype(int)
        return f"{y.max()} annual", str(y.max()), y == y.max()
    if name in ("fred_prime_rate", "eia_biofuel_feedstocks", "eia_monthly_ethanol"):
        p = pd.to_datetime(df["date" if "date" in cols else "period"])
        m = p.max()
        return f"{m:%B %Y}", f"{m:%Y-%m}", p == m
    if name.startswith("mmn_"):
        c = next((c for c in ("report_date", "report_end_date", "report_begin_date") if c in cols), None)
        if c:
            d = pd.to_datetime(df[c], errors="coerce", format="mixed")
            m = d.max()
            return f"report of {_fmt_day(m)}", m.date().isoformat(), d == m
    if name == "ers_oil_crops":
        my = df["Marketing_Year"].astype(str)
        m = max(my)
        return f"through marketing year {m}", None, my == m
    if name == "ers_costs_returns":
        y = pd.to_numeric(df["Year"], errors="coerce")
        return f"{int(y.max())} costs and returns", None, y == y.max()
    if name == "ers_cost_forecasts":
        ys = sorted(df["Year"].astype(str).unique())
        return "forecasts for " + " and ".join(s.rstrip("F") for s in ys if s.endswith("F")), None, df.index == df.index
    if name == "ers_farm_income":
        y = df["year"].astype(int)
        return f"through {y.max()}", None, y == y.max()
    if name == "ers_feed_grains":
        y = pd.to_numeric(df["year"], errors="coerce")
        return f"through {int(y.max())}", None, y == y.max()
    if name == "psd_country_balance":
        y = df["marketYear"].astype(int)
        return f"through marketing year {y.max()}/{(y.max() + 1) % 100:02d}", None, y == y.max()
    return "latest rows", None, df.index == df.index


def _parse_time(s) -> datetime | None:
    if s is None or (isinstance(s, float) and pd.isna(s)):
        return None
    t = pd.to_datetime(str(s), errors="coerce", format="mixed")
    if pd.isna(t):
        return None
    t = t.to_pydatetime()
    return t if t.tzinfo else t.replace(tzinfo=ET)


def describe(name: str, df: pd.DataFrame, release: dict | None = None):
    """Return (df to save, info) where info has latest_obs, latest_key, release_et, release_basis.

    A NASS frame may carry a load_time column; it is used here and dropped before saving.
    release: {"when": datetime or "YYYY-MM-DD[ HH:MM]" (ET), "basis": text, "vintage": label}
    from a fetcher that read the release time somewhere other than the rows.
    """
    info = {}
    try:
        label, key, mask = _latest(name, df)
    except Exception as e:  # never let the freshness label break a data refresh
        print(f"freshness {name}: {e!r}")
        label, key, mask = "latest rows", None, df.index == df.index
    when, basis = None, None
    if "load_time" in df.columns:
        lt = [t for t in (_parse_time(x) for x in df.loc[mask, "load_time"]) if t]
        if lt:
            when, basis = max(lt), "NASS Quick Stats load time of the latest rows"
        df = df.drop(columns="load_time")
    if when is None and "published_date" in df.columns:
        pt = [t for t in (_parse_time(x) for x in df.loc[mask, "published_date"]) if t]
        if pt:
            when, basis = max(pt), "AMS Market News published time"
    if when is None and release:
        when = release.get("when")
        when = _parse_time(when) if isinstance(when, str) else when
        basis = release.get("basis")
        if release.get("vintage"):
            label = release["vintage"]
            key = release.get("key") or key
    if key is None:
        # No dated period in the file: the vintage is the source's update date, or the content.
        key = when.date().isoformat() if when else "sha:" + hashlib.sha1(df.to_csv(index=False).encode()).hexdigest()[:12]
    if when is None:
        sched = scheduled_release(name, key)
        if sched:
            when, basis = sched
    info["latest_obs"] = label
    info["latest_key"] = key
    info["release_et"] = when.astimezone(ET).strftime("%Y-%m-%d %H:%M") if when and (when.hour or when.minute) \
        else (when.date().isoformat() if when else None)
    info["release_basis"] = basis if when else "not stated by the source"
    return df, info


def scheduled_release(name: str, key: str):
    """For sources that do not stamp a release time, the scheduled one, marked as such."""
    try:
        if name == "esr_weekly_by_country":  # week ends Thursday; report the following Thursday 8:30 ET
            d = date.fromisoformat(key) + timedelta(days=7)
            return datetime.combine(d, time(8, 30), ET), "scheduled time; the API gave none. Holiday weeks move it a day"
        if name == "fgis_weekly_inspections":  # week ends Thursday; report the following Monday 11:00 ET
            d = date.fromisoformat(key) + timedelta(days=4)
            return datetime.combine(d, time(11, 0), ET), "scheduled time; the file gave none. Holidays move it a day"
        if name == "wasde_us_balance":
            y, m = (int(x) for x in key.split("-"))
            t = wasde_release(y, m)
            if t:
                return t, "USDA WASDE schedule"
    except Exception:
        return None
    return None


# ---------------------------------------------------------------- page-side helpers

def page_updated(html: str) -> str | None:
    """ERS data product pages print 'Last updated: Tuesday, December 02, 2026'. Returns ISO date."""
    m = re.search(r"(?:Last\s+)?[Uu]pdated:?\s*(?:<[^>]*>\s*)*(?:[A-Za-z]+,\s*)?"
                  r"([A-Z][a-z]+\.? \d{1,2},? \d{4}|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})", html)
    if not m:
        i = html.lower().find("updated")
        print("page_updated: no date found;", "no 'updated' text on the page" if i < 0 else
              "text near 'updated': " + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[max(0, i - 80):i + 200])))
        return None
    t = pd.to_datetime(m.group(1).replace(".", ""), errors="coerce")
    return None if pd.isna(t) else t.date().isoformat()


def header_time(resp) -> datetime | None:
    """A response's Last-Modified header, as an aware datetime."""
    from email.utils import parsedate_to_datetime
    v = resp.headers.get("Last-Modified")
    try:
        return parsedate_to_datetime(v) if v else None
    except Exception:
        return None


# --- Expected newest period ------------------------------------------------------------------
# For series with no dated USDA calendar entry, or whose releases do not always add a period, the
# check is the newest period that should be in the file by a given day, from each source's usual
# lag. These rules need no yearly upkeep, unlike the dated calendar. Keys compare as text
# (YYYY, YYYY-MM, YYYY-MM-DD), matching the manifest's latest_key.

def _ym(d: date, back: int) -> str:
    m = d.year * 12 + d.month - 1 - back
    return f"{m // 12}-{m % 12 + 1:02d}"


def _yr(d: date, md: tuple[int, int], lag: int) -> str:
    return str(d.year - lag + (0 if (d.month, d.day) >= md else -1))


def _last_dated(key: str, before: date) -> str | None:
    t = [x.date() for x in _cal_times(key) if x.date() <= before]
    return t[-1].isoformat() if t else None


EXPECT = {
    # dataset: (rule, newest key expected on day d, or None when the rule cannot say)
    "barchart_nearby": ("Daily futures settles; the newest should be at most 4 days old.",
                        lambda d: (d - timedelta(days=4)).isoformat()),
    "barchart_july_futures": ("Daily futures settles; the newest should be at most 4 days old.",
                              lambda d: (d - timedelta(days=4)).isoformat()),
    "eia_weekly_diesel": ("Weekly, the Monday price, posted Monday afternoon; the newest should be at most 9 days old.",
                          lambda d: (d - timedelta(days=9)).isoformat()),
    "barchart_newcrop_futures": ("Daily futures closes; the newest should be at most 4 days old.",
                                 lambda d: (d - timedelta(days=4)).isoformat()),
    "mmn_indiana_grain_bids": ("Daily report on business days; the newest should be at most 4 days old.",
                               lambda d: (d - timedelta(days=4)).isoformat()),
    "mmn_illinois_production_cost": ("Every other week; the newest report should be at most 17 days old.",
                                     lambda d: (d - timedelta(days=17)).isoformat()),
    "worldbank_fertilizer": ("Monthly; last month's prices are posted in the first days of the month.",
                             lambda d: _ym(d - timedelta(days=10), 1)),
    "fred_prime_rate": ("Monthly average, posted in the first days of the next month.",
                        lambda d: _ym(d - timedelta(days=7), 1)),
    "nass_soybean_crush": ("Monthly, about two months behind (October crush comes out about December 1).",
                           lambda d: _ym(d - timedelta(days=5), 2)),
    "eia_biofuel_feedstocks": ("Monthly, at the end of the month for two months earlier.",
                               lambda d: _ym(d - timedelta(days=7), 3)),
    "eia_monthly_ethanol": ("Monthly in the Petroleum Supply Monthly, at the end of the month for two months earlier.",
                            lambda d: _ym(d - timedelta(days=7), 3)),
    "nass_land_values": ("Annual, early August.", lambda d: _yr(d, (8, 10), 0)),
    "nass_us_planted_acres": ("Annual; the current crop arrives with the June 30 Acreage report.",
                              lambda d: _yr(d, (7, 5), 0)),
    "nass_us_production": ("Annual; the current crop arrives with the August Crop Production report.",
                           lambda d: _yr(d, (8, 15), 0)),
    "nass_us_mya_price": ("Annual; a marketing year's average price is final about the end of September.",
                          lambda d: _yr(d, (10, 5), 1)),
    "nass_price_indexes": ("Annual averages, out with the January Agricultural Prices report.",
                           lambda d: _yr(d, (2, 5), 1)),
    "ers_feed_grains": ("Updated one to two business days after each WASDE.",
                        lambda d: _last_dated("wasde", d - timedelta(days=4))),
    "nass_acreage_detail": ("Updated with NASS acreage and production reports.",
                            lambda d: _last_dated("nass_crop_production", d - timedelta(days=3))),
    "ers_wheat_costs": ("Annual; the update date ERS posts on its page.",
                        lambda d: _last_dated("ers_costs_returns", d - timedelta(days=3))),
    "ers_costs_returns": ("Annual; the update date ERS posts on its page.",
                          lambda d: _last_dated("ers_costs_returns", d - timedelta(days=3))),
    "ers_cost_forecasts": ("Several times a year; the update date ERS posts on its page.",
                           lambda d: _last_dated("ers_cost_forecasts", d - timedelta(days=3))),
    "ers_farm_income": ("Three times a year; the update date ERS posts on its page.",
                        lambda d: _last_dated("ers_farm_income", d - timedelta(days=3))),
    "ers_oil_crops": ("Annual yearbook; the update date ERS posts on its page.",
                      lambda d: _last_dated("ers_oil_crops_yearbook", d - timedelta(days=3))),
    "usda_baseline_planted": ("Annual: early release in November, full release in February.",
                              lambda d: str(d.year + 9 + (1 if (d.month, d.day) >= (11, 20) else 0))),
}


def expected(name: str, checked: datetime) -> tuple[str, str | None] | None:
    """(rule text, newest key that should be in the file at the last check) or None if no rule."""
    if name not in EXPECT:
        return None
    rule, fn = EXPECT[name]
    return rule, fn(checked.astimezone(ET).date())
