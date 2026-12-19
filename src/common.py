"""Shared helpers: HTTP with retries, data paths, and change-aware CSV writes."""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
MANIFEST = DATA / "manifest.json"
# Licensed data (Barchart futures) lives here for one workflow run only: never committed or published.
PRIVATE = ROOT / "private_data"
PRIVATE.mkdir(exist_ok=True)

SESSION = requests.Session()
SESSION.headers["User-Agent"] = "outlook-charts/0.1 (GitHub Actions data refresh)"


class HTTPError(RuntimeError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _redact(url: str) -> str:
    """Keep API keys out of the Actions log."""
    import re
    return re.sub(r"(key|api_key)=[^&]+", r"\1=***", url)


def get(url: str, *, params=None, headers=None, tries: int = 4, timeout: int = 120):
    """GET with exponential backoff. USDA endpoints are slow right after a release."""
    last = None
    for i in range(tries):
        try:
            r = SESSION.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 200:
                return r
            last = HTTPError(r.status_code, f"{r.status_code} {r.reason} for {_redact(r.url)}: {r.text[:200]}")
            if 400 <= r.status_code < 500 and r.status_code != 429:
                break  # a bad request or a refused key will not succeed on retry
        except requests.RequestException as e:  # network hiccup
            last = e
        time.sleep(5 * 2**i)
    raise last


def require_env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if not v:
        raise SystemExit(f"Missing secret {name}. Add it under Settings > Secrets and variables > Actions.")
    return v


def write_csv(df: pd.DataFrame, name: str, source: str, release: dict | None = None, private: bool = False) -> bool:
    """Write data/<name>.csv only when the content changed; record the fetch in manifest.json.

    private=True writes to private_data/ instead (gitignored, so the file never reaches the public
    repo); the manifest still records its dates, which carry no prices.

    The manifest also records which vintage of data the file holds (latest_obs, latest_key), when
    the source released it (release_et, release_basis; see freshness.py), and first_seen_utc, the
    first run that saw this vintage. first_seen_utc changes only when a new vintage arrives, not
    on revisions or reruns, so the page can show when new data really came in.

    Returns True when the file changed, so the workflow commits only real updates.
    """
    import freshness
    df, info = freshness.describe(name, df, release)
    path = (PRIVATE if private else DATA) / f"{name}.csv"
    new = df.to_csv(index=False)
    old = path.read_text() if path.exists() else None
    changed = new != old
    if changed:
        path.write_text(new)
    man = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}
    entry = man.get(name, {})
    had_history = "updated_utc" in entry
    prev_key = entry.get("latest_key")
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    entry.update(
        source=source,
        rows=len(df),
        sha1=hashlib.sha1(new.encode()).hexdigest()[:12],
        checked_utc=now,
        **info,
    )
    if prev_key != info["latest_key"]:
        if prev_key is None and had_history and not changed:
            # Files fetched before vintages were tracked: the earliest record we have is the last
            # content change, so the page says "by" that time rather than claiming the moment.
            entry["first_seen_utc"] = entry["updated_utc"]
            entry["first_seen_backfilled"] = True
        else:
            entry["first_seen_utc"] = now
            entry.pop("first_seen_backfilled", None)
    if changed:
        entry["updated_utc"] = now
    man[name] = entry
    MANIFEST.write_text(json.dumps(man, indent=2, sort_keys=True))
    print(f"{name}: {'UPDATED' if changed else 'unchanged'} ({len(df)} rows); latest {info['latest_obs']}, "
          f"released {info['release_et'] or 'n/a'} ({info['release_basis']})"
          f"{'; NEW VINTAGE' if prev_key != info['latest_key'] else ''}")
    return changed


def marketing_year_now(month_start: int = 9) -> int:
    """Corn and soybeans: U.S. marketing year starts Sep 1. MY 2025 = Sep 2025-Aug 2026."""
    t = datetime.now(timezone.utc)
    return t.year if t.month >= month_start else t.year - 1


# FAS Open Data moved behind an API gateway at api.fas.usda.gov (key in "X-Api-Key").
# The older host still answers for some keys, with the key in "API_KEY". Try the gateway
# first and remember whichever host accepts the key for the rest of the run.
FAS_HOSTS = [
    ("https://api.fas.usda.gov", "X-Api-Key"),
    ("https://apps.fas.usda.gov/OpenData", "API_KEY"),
]
_fas_host = None


def fas_get(path: str):
    """GET an FAS Open Data path such as /api/psd/countries; returns parsed JSON."""
    global _fas_host
    key = require_env("FAS_API_KEY")
    hosts = [_fas_host] if _fas_host else FAS_HOSTS
    last = None
    for base, header in hosts:
        try:
            r = get(base + path, headers={header: key, "Accept": "application/json"})
            _fas_host = (base, header)
            return r.json()
        except Exception as e:
            last = e
            print(f"FAS {base}{path}: {e}")
    raise last


def optional_env(name: str, what: str) -> str | None:
    """A secret that only some charts need. Missing: print a GitHub warning and return None, so
    the fetcher can exit cleanly and the rest of the site still builds."""
    v = os.environ.get(name, "").strip()
    if not v:
        print(f"::warning::{name} is not set, so {what} will not update. "
              f"Add it under Settings > Secrets and variables > Actions.")
        return None
    return v
