"""Planted-acreage models for corn, soybeans and wheat, compared out of sample.

Five specifications are estimated on planting years 2000 onward and each is scored by a
rolling-origin forecast: for every year from OOS_FROM on, the model is re-estimated on earlier years
only and forecasts that year from the information a farmer had in February (that year's February
futures, last year's acres, a yield trend fitted to earlier years). Two benchmarks are scored the same
way: last year's acres, and NASS's March Prospective Plantings. The model with the lowest average
out-of-sample error across the three crops is the best model; M6 carries the forecast on the site.

  M1  Levels, Jan-Mar futures and two price ratios (the first version on the site)
  M2  Logs, February futures (log acres on log lagged acres and log prices; no ratio terms)
  M3  Expected net returns: February futures x trend yield - ERS operating costs, $100 per acre
  M4  M2 with wheat split: winter wheat taken as sown (NASS January seedings when out, otherwise an
      equation on the August 15 - September 14 July wheat price), spring and durum wheat modeled
  M5  M4 estimated by ridge regression, the penalty chosen by leave-one-out cross-validation
  M6  Shares and total: log total corn+soybean+wheat acres on its own lag and log February futures; each
      crop's logit share of that total on its lagged logit share and log February futures (wheat also on
      log winter wheat sown, set as in M4); shares rescaled to sum to one; a 2019 dummy in every
      equation, set to zero when forecasting. Highlighted on the site.

The ensemble is the equal-weight average of M1 to M6.

Every equation in a model has the same right-hand side except M4/M5's winter wheat equation, so
seemingly unrelated regression gives the same coefficients as OLS equation by equation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CROPS = ["CORN", "SOYBEANS", "WHEAT"]
FIRST = 2000      # first planting year with futures prices
OOS_FROM = 2013   # first year scored out of sample (NASS March intentions start in 2012; M1 needs 13 years)
Z95 = 1.96

SD = {
    "CORN": "CORN - ACRES PLANTED", "SOYBEANS": "SOYBEANS - ACRES PLANTED", "WHEAT": "WHEAT - ACRES PLANTED",
    "WW": "WHEAT, WINTER - ACRES PLANTED", "SPR": "WHEAT, SPRING, (EXCL DURUM) - ACRES PLANTED",
    "DUR": "WHEAT, SPRING, DURUM - ACRES PLANTED",
    "Y_CORN": "CORN, GRAIN - YIELD, MEASURED IN BU / ACRE", "Y_SOYBEANS": "SOYBEANS - YIELD, MEASURED IN BU / ACRE",
    "Y_WHEAT": "WHEAT - YIELD, MEASURED IN BU / ACRE",
}

LABEL = {
    "const": "Constant",
    "L_CORN": "Corn acres, previous year", "L_SOYBEANS": "Soybean acres, previous year",
    "L_WHEAT": "Wheat acres, previous year", "L_SW": "Spring and durum wheat acres, previous year",
    "L_WW": "Winter wheat acres, previous year", "WW": "Winter wheat acres sown for this year",
    "Fjm_CORN": "December corn futures, Jan-Mar ($/bu)", "Fjm_SOYBEANS": "November soybean futures, Jan-Mar ($/bu)",
    "Fjm_WHEAT": "July wheat futures, Jan-Mar ($/bu)",
    "Rjm_SC": "Soybean ÷ corn futures ratio", "Rjm_WC": "Wheat ÷ corn futures ratio",
    "F_CORN": "December corn futures, February ($/bu)", "F_SOYBEANS": "November soybean futures, February ($/bu)",
    "F_WHEAT": "July wheat futures, February ($/bu)", "F_WFALL": "July wheat futures, Aug 15-Sep 14 before ($/bu)",
    "R_CORN": "Corn expected net return ($100/acre)", "R_SOYBEANS": "Soybean expected net return ($100/acre)",
    "R_WHEAT": "Wheat expected net return ($100/acre)",
    "L_LBASE": "Log total acres (corn + soybeans + wheat), previous year",
    "lF_CORN": "Log December corn futures, February", "lF_SOYBEANS": "Log November soybean futures, February",
    "lF_WHEAT": "Log July wheat futures, February", "D19": "2019 (wet spring) dummy",
    "LS_CORN": "Logit corn share, previous year", "LS_SOYBEANS": "Logit soybean share, previous year",
    "LS_WHEAT": "Logit wheat share, previous year", "lWW": "Log winter wheat acres sown for this year",
}
EQ_LABEL = {"CORN": "Corn", "SOYBEANS": "Soybeans", "WHEAT": "Wheat", "SW": "Spring and durum wheat",
            "WW": "Winter wheat", "LBASE": "Log total acres", "S_CORN": "Logit corn share",
            "S_SOYBEANS": "Logit soybean share", "S_WHEAT": "Logit wheat share"}


# ------------------------------------------------------------------ data

def _series(det, key, pattern):
    d = det[(det.short_desc == SD[key]) & det.reference_period_desc.astype(str).str.fullmatch(pattern)]
    return pd.to_numeric(d.value, errors="coerce").groupby(d.year.astype(int)).last()


def _costs(ctx):
    """ERS total operating costs, $ per planted acre, by crop and year (history, then forecasts)."""
    out = {}
    for crop, hist, fc, names in (("CORN", ctx.get("car"), ctx.get("car_fc"), ("Corn",)),
                                  ("SOYBEANS", ctx.get("car"), ctx.get("car_fc"), ("Soybean", "Soybeans")),
                                  ("WHEAT", ctx.get("wcost"), ctx.get("wcost"), ("Wheat",))):
        s = pd.Series(dtype=float)
        for d in (fc, hist):  # history last, so it overwrites a forecast for the same year
            if d is None or d.empty:
                continue
            d = d[d.Commodity.astype(str).str.strip().isin(names)
                  & d.Item.astype(str).str.strip().str.lower().eq("total, operating costs")]
            yr = pd.to_numeric(d.Year.astype(str).str.extract(r"(\d{4})")[0], errors="coerce")
            v = pd.to_numeric(d.Value, errors="coerce")
            s = pd.concat([s, pd.Series(v.to_numpy(), index=yr.to_numpy())]).dropna()
            s = s[~s.index.duplicated(keep="last")]
        out[crop] = s
    return out


def _trend_yield(y: pd.Series, year: int):
    h = y[(y.index < year) & (y.index >= 1990)].dropna()
    if len(h) < 8:
        return np.nan
    b = np.polyfit(h.index.to_numpy(float), h.to_numpy(float), 1)
    return float(np.polyval(b, year))


def panel(ctx):
    """One row per planting year with acres, prices, costs and the regressors every model uses."""
    a, f = ctx.get("acres"), ctx.get("bcf")
    if a is None or f is None or f.empty:
        return None
    A = a.pivot_table(index="year", columns="crop", values="planted_acres") / 1e6
    f = f.set_index("year")
    last = int(max(A.index.max(), f.index.max()))
    P = pd.DataFrame(index=pd.RangeIndex(1990, last + 1, name="year"))
    for c in CROPS:
        P[c] = A.get(c)
    det = ctx.get("acdet")
    if det is not None and not det.empty:
        P["WW"] = _series(det, "WW", "YEAR") / 1e6
        P["SW"] = (_series(det, "SPR", "YEAR") + _series(det, "DUR", "YEAR")) / 1e6
        P["WW_SEED"] = _series(det, "WW", r".*DEC.*") / 1e6  # Winter Wheat Seedings (Dec 1 survey, January)
        for c in CROPS:
            P[f"PP_{c}"] = _series(det, c, r".*MAR.*") / 1e6
            P[f"Y_{c}"] = _series(det, f"Y_{c}", "YEAR")
    for c in ("WW", "SW", "WW_SEED", *[f"PP_{c}" for c in CROPS], *[f"Y_{c}" for c in CROPS]):
        if c not in P:
            P[c] = np.nan
    # Futures, $/bu. February average where the window has closed, else the Jan-to-date average or
    # the latest close (the fetcher's corn_close etc.).
    num = lambda col: pd.to_numeric(f[col], errors="coerce") / 100 if col in f else pd.Series(np.nan, index=f.index)
    for c, k in (("CORN", "corn"), ("SOYBEANS", "soy"), ("WHEAT", "wheat")):
        P[f"Fjm_{c}"] = num(f"{k}_close")
        P[f"F_{c}"] = num(f"{k}_feb").reindex(P.index).fillna(P[f"Fjm_{c}"])
    P["F_WFALL"] = num("wheat_fall")
    P["Rjm_SC"], P["Rjm_WC"] = P.Fjm_SOYBEANS / P.Fjm_CORN, P.Fjm_WHEAT / P.Fjm_CORN
    P["price_basis"] = f["window"].reindex(P.index).where(num("corn_feb").reindex(P.index).isna(), "February average")
    # Expected net return: February futures x trend yield (fitted to earlier years) - operating costs.
    cost = _costs(ctx)
    for c in CROPS:
        ty = [_trend_yield(P[f"Y_{c}"], y) for y in P.index]
        P[f"TY_{c}"] = ty
        P[f"OC_{c}"] = cost[c].reindex(P.index)
        P[f"R_{c}"] = (P[f"F_{c}"] * P[f"TY_{c}"] - P[f"OC_{c}"]) / 100
    for c in (*CROPS, "WW", "SW"):
        P[f"L_{c}"] = P[c].shift(1)
    # USDA baseline: the vintage "projections to V" projects the crop planted in V - 9.
    bl = ctx.get("baseline")
    for c in CROPS:
        P[f"BL_{c}"] = np.nan
    if bl is not None and not bl.empty:
        b = bl[(bl.year.astype(int) == bl.vintage.astype(int) - 9)]
        for c in CROPS:
            v = b[b.crop == c].groupby("year").value.first()
            v = v / 1000 if v.median() > 1000 else v      # thousand acres -> million acres
            P[f"BL_{c}"] = v.reindex(P.index)
    return P


# ------------------------------------------------------------------ estimators

def ols(y, X):
    n, k = X.shape
    XtXi = np.linalg.pinv(X.T @ X)
    b = XtXi @ X.T @ y
    e = y - X @ b
    s2 = e @ e / max(n - k, 1)
    r2 = 1 - (e @ e) / ((y - y.mean()) @ (y - y.mean()))
    return dict(b=b, se=np.sqrt(np.diag(XtXi) * s2), s=float(np.sqrt(s2)), XtXi=XtXi, r2=float(r2), n=n, k=k,
                method="ols")


def ridge(y, X):
    """Ridge on standardized regressors (constant unpenalized); penalty by leave-one-out CV."""
    n, k = X.shape
    mu, sd = X[:, 1:].mean(0), X[:, 1:].std(0)
    sd[sd == 0] = 1
    Z = np.column_stack([np.ones(n), (X[:, 1:] - mu) / sd])
    D = np.eye(k)
    D[0, 0] = 0
    best = None
    for lam in np.logspace(-3, 3, 31):
        M = np.linalg.inv(Z.T @ Z + lam * D)
        g = M @ Z.T @ y
        h = np.einsum("ij,jk,ik->i", Z, M, Z)
        e = y - Z @ g
        cv = np.mean((e / np.clip(1 - h, 1e-6, None)) ** 2)
        if best is None or cv < best[0]:
            best = (cv, lam, g, e, h)
    cv, lam, g, e, h = best
    b = np.r_[g[0] - (g[1:] * mu / sd).sum(), g[1:] / sd]
    df = h.sum()
    s2 = e @ e / max(n - df, 1)
    r2 = 1 - (e @ e) / ((y - y.mean()) @ (y - y.mean()))
    return dict(b=b, se=np.full(k, np.nan), s=float(np.sqrt(s2)), XtXi=None, r2=float(r2), n=n, k=k,
                method="ridge", lam=float(lam), df=float(df))


# ------------------------------------------------------------------ specifications

def _spec(key):
    lag3 = ["L_CORN", "L_SOYBEANS", "L_WHEAT"]
    if key == "M1":
        regs = ["const", *lag3, "Fjm_CORN", "Fjm_SOYBEANS", "Fjm_WHEAT", "Rjm_SC", "Rjm_WC"]
        return dict(name="Levels, Jan-Mar futures and price ratios (original)", log=False, split=False,
                    eqs={c: regs for c in CROPS}, method=ols)
    if key == "M2":
        regs = ["const", *lag3, "F_CORN", "F_SOYBEANS", "F_WHEAT"]
        return dict(name="Logs, February futures", log=True, split=False, eqs={c: regs for c in CROPS}, method=ols)
    if key == "M3":
        regs = ["const", *lag3, "R_CORN", "R_SOYBEANS", "R_WHEAT"]
        return dict(name="Expected net returns, February futures", log=False, split=False,
                    eqs={c: regs for c in CROPS}, method=ols)
    regs = ["const", "L_CORN", "L_SOYBEANS", "L_SW", "WW", "F_CORN", "F_SOYBEANS", "F_WHEAT"]
    ww = ["const", "L_WW", "L_CORN", "L_SOYBEANS", "F_WFALL"]
    name = "Logs, February futures, winter wheat taken as sown"
    return dict(name=name + (" (ridge)" if key == "M5" else ""), log=True, split=True,
                eqs={"CORN": regs, "SOYBEANS": regs, "SW": regs, "WW": ww}, method=ridge if key == "M5" else ols)


LOGGED = {"const", "Rjm_SC", "Rjm_WC", "R_CORN", "R_SOYBEANS", "R_WHEAT"}


def _design(P, regs, log):
    X = pd.DataFrame(index=P.index)
    for r in regs:
        if r == "const":
            X[r] = 1.0
        else:
            v = P[r]
            X[r] = np.log(v.where(v > 0)) if (log and r not in LOGGED) else v
    return X


def _target(P, eq, log):
    y = P[eq]
    return np.log(y.where(y > 0)) if log else y


def fit(P, key, years):
    """Estimate a model on the given planting years; returns {equation: fitted dict}."""
    sp = _spec(key)
    out = {}
    for eq, regs in sp["eqs"].items():
        X, y = _design(P, regs, sp["log"]), _target(P, eq, sp["log"])
        ok = X.join(y.rename("_y")).loc[[t for t in years if t in P.index]].dropna()
        if len(ok) < len(regs) + 4:
            return None
        r = sp["method"](ok["_y"].to_numpy(float), ok[regs].to_numpy(float))
        r.update(regs=regs, first=int(ok.index.min()), last=int(ok.index.max()))
        out[eq] = r
    return out


def predict(P, key, m, t, oos_rmse=None):
    """Forecast for planting year t: {crop: (point, low, high)} in million acres, plus how winter
    wheat was set (M4/M5)."""
    sp = _spec(key)

    def one(eq, override=None):
        regs, r = m[eq]["regs"], m[eq]
        row = P.loc[[t]].copy()
        if override:
            for c, v in override.items():
                row[c] = v
        x = _design(row, regs, sp["log"]).iloc[0].to_numpy(float)
        if np.isnan(x).any():
            return None
        yhat = float(x @ r["b"])
        sef = float(np.sqrt(r["s"] ** 2 * (1 + x @ r["XtXi"] @ x))) if r["XtXi"] is not None else r["s"]
        return yhat, sef

    out, note = {}, None
    if not sp["split"]:
        for c in CROPS:
            v = one(c)
            if v is None:
                return None, None
            yhat, sef = v
            if sp["log"]:
                out[c] = (np.exp(yhat), np.exp(yhat - Z95 * sef), np.exp(yhat + Z95 * sef))
            else:
                out[c] = (yhat, yhat - Z95 * sef, yhat + Z95 * sef)
        return out, note
    seed = P.at[t, "WW_SEED"] if t in P.index else np.nan
    if np.isfinite(seed):
        ww, ww_sd, note = float(seed), 0.0, "NASS winter wheat seedings report"
    else:
        v = one("WW")
        if v is None:
            return None, None
        ww, ww_sd, note = float(np.exp(v[0])), float(np.exp(v[0]) * v[1]), "winter wheat equation, on last fall's July wheat price"
    for eq in ("CORN", "SOYBEANS", "SW"):
        v = one(eq, {"WW": ww})
        if v is None:
            return None, None
        yhat, sef = v
        out[eq] = (np.exp(yhat), np.exp(yhat - Z95 * sef), np.exp(yhat + Z95 * sef), np.exp(yhat) * sef)
    sw = out.pop("SW")
    tot, sd = sw[0] + ww, float(np.hypot(sw[3], ww_sd))
    out = {c: v[:3] for c, v in out.items()}
    out["WHEAT"] = (tot, tot - Z95 * sd, tot + Z95 * sd)
    out["_WW"], out["_SW"] = ww, sw[0]
    if sp["method"] is ridge and oos_rmse:  # ridge has no textbook interval: use its out-of-sample error
        for c in CROPS:
            p = out[c][0]
            out[c] = (p, p - Z95 * oos_rmse[c], p + Z95 * oos_rmse[c])
    return out, note


# ------------------------------------------------------------------ M6: shares of a modeled total

M6_NAME = "Shares of a modeled total, winter wheat taken as sown"
M6_PRICES = ["lF_CORN", "lF_SOYBEANS", "lF_WHEAT"]


def _m6_columns(P):
    P = P.copy()
    P["BASE"] = P[CROPS].sum(axis=1, min_count=3)
    P["LBASE"] = np.log(P.BASE)
    P["L_LBASE"] = P.LBASE.shift(1)
    for c in CROPS:
        sh = P[c] / P.BASE
        P[f"S_{c}"] = np.log(sh / (1 - sh))
        P[f"LS_{c}"] = P[f"S_{c}"].shift(1)
        P[f"lF_{c}"] = np.log(P[f"F_{c}"].where(P[f"F_{c}"] > 0))
    P["D19"] = (P.index == 2019).astype(float)
    P["lWW"] = np.log(P.WW_SEED.fillna(P.WW))
    return P


def _m6_eqs(years):
    eqs = {"LBASE": ["const", "L_LBASE", *M6_PRICES]}
    for c in CROPS:
        eqs[f"S_{c}"] = ["const", f"LS_{c}", *M6_PRICES] + (["lWW"] if c == "WHEAT" else [])
    if 2019 in years:
        eqs = {e: r + ["D19"] for e, r in eqs.items()}
    return eqs


def fit_m6(P, years):
    Q = _m6_columns(P)
    yrs = [t for t in years if t in Q.index]
    out = {}
    for eq, regs in _m6_eqs(yrs).items():
        X = _design(Q, regs, False)
        ok = X.join(Q[eq].rename("_y")).loc[yrs].dropna()
        if len(ok) < len(regs) + 4:
            return None
        r = ols(ok["_y"].to_numpy(float), ok[regs].to_numpy(float))
        r.update(regs=regs, first=int(ok.index.min()), last=int(ok.index.max()))
        out[eq] = r
    ww = fit(P, "M4", years)  # winter wheat equation for years before the seedings report
    out["_ww"] = ww["WW"] if ww else None
    return out


def predict_m6(P, m, t, oos_rmse=None):
    Q = _m6_columns(P)
    row = Q.loc[[t]].copy()
    row["D19"] = 0.0
    note = "NASS winter wheat seedings report"
    if not np.isfinite(row.lWW.iloc[0]) or not np.isfinite(Q.at[t, "WW_SEED"]):
        if m.get("_ww") is None:
            return None, None
        w = m["_ww"]
        x = _design(P.loc[[t]], w["regs"], True).iloc[0].to_numpy(float)
        if np.isnan(x).any():
            return None, None
        row["lWW"] = float(x @ w["b"])
        note = "winter wheat equation, on last fall's July wheat price"
    val = {}
    for eq in ["LBASE", *[f"S_{c}" for c in CROPS]]:
        x = _design(row, m[eq]["regs"], False).iloc[0].to_numpy(float)
        if np.isnan(x).any():
            return None, None
        val[eq] = float(x @ m[eq]["b"])
    base = np.exp(val["LBASE"])
    sh = {c: 1 / (1 + np.exp(-val[f"S_{c}"])) for c in CROPS}
    tot = sum(sh.values())
    out = {}
    for c in CROPS:
        p = base * sh[c] / tot
        half = Z95 * oos_rmse[c] if oos_rmse and np.isfinite(oos_rmse[c]) else np.nan
        out[c] = (p, p - half, p + half)
    out["_BASE"] = base
    return out, note


def _complete(P, t):
    return all(np.isfinite(P.at[t, c]) for c in CROPS) if t in P.index else False


def run(ctx):
    P = panel(ctx)
    if P is None:
        return None
    hist = [t for t in P.index if t >= FIRST and _complete(P, t) and np.isfinite(P.at[t, "Fjm_CORN"])]
    if len(hist) < 15:
        return None
    future = [t for t in P.index if t > max(hist) and np.isfinite(P.at[t, "F_CORN"]) and np.isfinite(P.at[t - 1, "CORN"])]
    if not future:
        return None
    T = max(future)
    keys = ["M1", "M2", "M3", "M4", "M5"]
    oos_years = [t for t in hist if t >= OOS_FROM]
    err = {k: {c: [] for c in CROPS} for k in keys + ["M6", "ENS", "naive", "baseline", "pp"]}
    for t in oos_years:
        got = {}
        train = [y for y in hist if y < t]
        for k in keys:
            m = fit(P, k, train)
            if m is None:
                continue
            f, _ = predict(P, k, m, t)
            if f is None:
                continue
            got[k] = f
            for c in CROPS:
                err[k][c].append((t, f[c][0] - P.at[t, c]))
        m6 = fit_m6(P, train)
        f6 = predict_m6(P, m6, t)[0] if m6 else None
        if f6:
            got["M6"] = f6
            for c in CROPS:
                err["M6"][c].append((t, f6[c][0] - P.at[t, c]))
        if len(got) == len(keys) + 1:  # equal-weight ensemble, scored only in years every model forecast
            for c in CROPS:
                err["ENS"][c].append((t, np.mean([g[c][0] for g in got.values()]) - P.at[t, c]))
        for c in CROPS:
            err["naive"][c].append((t, P.at[t - 1, c] - P.at[t, c]))
            for k, col in (("pp", f"PP_{c}"), ("baseline", f"BL_{c}")):
                if np.isfinite(P.at[t, col]):
                    err[k][c].append((t, P.at[t, col] - P.at[t, c]))
    rmse = {k: {c: (float(np.sqrt(np.mean([e ** 2 for _, e in v]))) if v else np.nan, len(v))
                for c, v in d.items()} for k, d in err.items()}
    models = {}
    for k in keys:
        m = fit(P, k, hist)
        if m is None:
            continue
        r = {c: rmse[k][c][0] for c in CROPS}
        f, note = predict(P, k, m, T, oos_rmse=r)
        if f is None:
            continue
        complete = all(rmse[k][c][1] == len(oos_years) for c in CROPS)
        models[k] = dict(key=k, name=_spec(k)["name"], log=_spec(k)["log"], eqs=m, fc=f, ww_note=note,
                         rmse=r, mean_rmse=float(np.mean(list(r.values()))) if complete else np.nan)
    m6 = fit_m6(P, hist)
    if m6:
        r = {c: rmse["M6"][c][0] for c in CROPS}
        f, note = predict_m6(P, m6, T, oos_rmse=r)
        if f is not None:
            complete = all(rmse["M6"][c][1] == len(oos_years) for c in CROPS)
            models["M6"] = dict(key="M6", name=M6_NAME, log=False, eqs={e: q for e, q in m6.items() if not e.startswith("_")},
                                fc=f, ww_note=note, rmse=r,
                                mean_rmse=float(np.mean(list(r.values()))) if complete else np.nan)
    if not models:
        return None
    scored = {k: v for k, v in models.items() if np.isfinite(v["mean_rmse"])}
    best = min(scored, key=lambda k: scored[k]["mean_rmse"]) if scored else "M1" if "M1" in models else next(iter(models))
    ens = None
    if len(models) == len(keys) + 1:
        r = {c: rmse["ENS"][c][0] for c in CROPS}
        fc = {}
        for c in CROPS:
            pt = float(np.mean([m["fc"][c][0] for m in models.values()]))
            half = 1.96 * r[c] if np.isfinite(r[c]) else np.nan
            fc[c] = (pt, pt - half, pt + half)
        ens = dict(key="ENS", name="Ensemble: equal-weight average of M1 to M6", fc=fc, rmse=r,
                   mean_rmse=float(np.mean(list(r.values()))))
    head = "M6" if "M6" in models else best
    return dict(ens=ens, err=err, P=P, T=int(T), models=models, best=best, head=head, rmse=rmse, oos=(min(oos_years), max(oos_years)),
                n_oos=len(oos_years), hist=(min(hist), max(hist)),
                last={c: float(P.at[T - 1, c]) for c in CROPS}, basis=str(P.at[T, "price_basis"]))
