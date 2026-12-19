"""Build the GitHub Pages site: one interactive chart per section, each with a plain-language
description, the exact series used, a full source citation, and a CSV of the plotted data.

Charts that lack their input data are listed with a note instead of failing the build.
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

from common import DATA, MANIFEST, PRIVATE, ROOT
import freshness as fr

SITE = ROOT / "site"
(SITE / "data").mkdir(parents=True, exist_ok=True)

# ---- Site theme. One set of rules for every chart (the table CSS in site_template.html matches):
#  * Color means the same thing everywhere. Crops own gold (corn), green (soybeans) and blue (wheat),
#    which pass every color-blindness check as a set, in light and dark mode. No orange anywhere.
#  * Anything that is not a crop (costs, income, countries, indexes) draws from SERIES, which leaves out
#    the crop hues so a gold line always means corn. One such series alone is violet.
#  * Comparisons (averages, earlier years, fits, the world total) are gray; reference lines lighter gray.
#  * A projection is the series' own color, dotted; the latest value a filled diamond with a dark
#    outline; a projected point an open diamond.
#  * Fertilizer products need eight colors, so they use the full reference order in fixed slots.
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
COLOR = {"CORN": "#B58500", "SOYBEANS": "#2E7D4F", "WHEAT": "#3D6BB3"}
VIOLET, TEAL, RUST, ROSE, RED = "#6a4ce2", "#00897b", "#B5462B", "#d6589b", "#ec4647"
SERIES = [VIOLET, TEAL, RUST, ROSE]            # non-crop categories, in this order
ACCENT = VIOLET                                      # a single non-crop series
GRAY, LIGHT = "#8a8a8a", "#b5b5b5"                   # comparison series; reference lines
COUNTRY = {"US": VIOLET, "BR": TEAL, "AR": RUST, "UP": ROSE}
LABEL = {"CORN": "Corn", "SOYBEANS": "Soybeans"}
DIAMOND = dict(symbol="diamond", size=14, line=dict(color=INK, width=1.5))


def tint(hexcolor, alpha):
    """A hex color at the given opacity (area fills use the series hue, lightened)."""
    h = hexcolor.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{alpha})"

CITE = {
    "nass": ("U.S. Department of Agriculture, National Agricultural Statistics Service. Quick Stats database: "
             "Crop Production and Agricultural Prices series. https://quickstats.nass.usda.gov/"),
    "psd": ("U.S. Department of Agriculture, Foreign Agricultural Service. Production, Supply and Distribution "
            "(PSD) Online database, released with the World Agricultural Supply and Demand Estimates (WASDE). "
            "https://apps.fas.usda.gov/psdonline/"),
    "esr": ("U.S. Department of Agriculture, Foreign Agricultural Service. U.S. Export Sales Reporting (ESR) "
            "weekly data. https://apps.fas.usda.gov/export-sales/"),
    "ers_feed": ("U.S. Department of Agriculture, Economic Research Service. Feed Grains Database: Yearbook Tables. "
                 "https://www.ers.usda.gov/data-products/feed-grains-database/"),
    "ers_car": ("U.S. Department of Agriculture, Economic Research Service. Commodity Costs and Returns, corn, "
                "soybeans and wheat, and Cost-of-Production Forecasts for Major U.S. Field Crops. "
                "https://www.ers.usda.gov/data-products/commodity-costs-and-returns"),
    "ers_oil": ("U.S. Department of Agriculture, Economic Research Service. Oil Crops Yearbook. "
                "https://www.ers.usda.gov/data-products/oil-crops-yearbook"),
    "ers_fiw": ("U.S. Department of Agriculture, Economic Research Service. Farm Income and Wealth Statistics. "
                "https://www.ers.usda.gov/data-products/farm-income-and-wealth-statistics"),
    "eia": ("U.S. Energy Information Administration. Monthly Biofuels Capacity and Feedstocks Update; Weekly "
            "Petroleum Status Report; Petroleum Supply Monthly; Gasoline and Diesel Fuel Update. https://www.eia.gov/biofuels/update/, "
            "https://www.eia.gov/petroleum/supply/weekly/ and https://www.eia.gov/petroleum/gasdiesel/"),
    "mmn": ("U.S. Department of Agriculture, Agricultural Marketing Service, Market News. Illinois Production Cost "
            "Report (bi-weekly, report 3195) and Indiana Grain Bids (daily, report 3463). "
            "https://mymarketnews.ams.usda.gov/"),
    "fred": ("Board of Governors of the Federal Reserve System, H.15 Selected Interest Rates, Bank Prime Loan Rate "
             "(MPRIME), retrieved from FRED, Federal Reserve Bank of St. Louis. https://fred.stlouisfed.org/series/MPRIME"),
    "wasde": ("U.S. Department of Agriculture, Office of the Chief Economist, World Agricultural Outlook Board. "
              "World Agricultural Supply and Demand Estimates (WASDE), report data in CSV format. "
              "https://www.usda.gov/oce/commodity-markets/wasde/historical-wasde-report-data"),
    "worldbank": ("World Bank. Commodity Price Data (The Pink Sheet), monthly prices. "
                  "https://www.worldbank.org/en/research/commodity-markets"),
    "baseline": ("U.S. Department of Agriculture, Interagency Agricultural Projections Committee. USDA Agricultural "
                 "Baseline Projections (early-release and full-release tables), via the ERS Agricultural Baseline "
                 "Database. https://www.ers.usda.gov/data-products/agricultural-baseline-database"),
    "barchart": ("Barchart. OnDemand getHistory API, CBOT corn, soybean and wheat futures daily prices. "
                 "https://www.barchart.com/ondemand/api/getHistory"),
    "fgis": ("U.S. Department of Agriculture, Agricultural Marketing Service, Federal Grain Inspection Service. "
             "Export Grain Inspections, yearly certificate files. "
             "https://fgisonline.ams.usda.gov/ExportGrainReport/"),
}

_ax = dict(showline=True, linecolor=AXIS, linewidth=1, ticks="outside", tickcolor=AXIS, ticklen=4,
           tickfont=dict(color=INK2, size=12), title=dict(font=dict(color=INK2, size=13)), zeroline=False,
           automargin=True)
pio.templates["outlook"] = go.layout.Template(
    layout=dict(
        font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", size=13, color=INK),
        paper_bgcolor="#ffffff", plot_bgcolor="#ffffff", colorway=SERIES,
        xaxis=dict(**_ax, showgrid=False), yaxis=dict(**_ax, showgrid=True, gridcolor=GRID, gridwidth=1),
        legend=dict(font=dict(color=INK2, size=12), bgcolor="rgba(255,255,255,0)"),
        hoverlabel=dict(bgcolor="#ffffff", bordercolor=AXIS, font=dict(color=INK, size=12)),
        annotationdefaults=dict(font=dict(color=INK2, size=12)),
    ),
    data=dict(scatter=[go.Scatter(line=dict(width=2), marker=dict(size=8))]),
)
LAYOUT = dict(
    template="outlook", hovermode="x unified", height=420,
    # Legend below the plot: above it, a horizontal legend covers the panel titles ("Corn", "Soybeans").
    margin=dict(l=60, r=20, t=50, b=50),
    legend=dict(orientation="h", x=0, xanchor="left", y=-0.2, yanchor="top"),
    font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", size=13),
)


def load(name, **kw):
    p = DATA / f"{name}.csv"
    if not p.exists():
        p = PRIVATE / f"{name}.csv"  # licensed data, present only during a workflow run
    return pd.read_csv(p, **kw) if p.exists() else None


def load_psd():
    """PSD with one row per crop, country, year and attribute (a refresh once appended duplicates)."""
    p = load("psd_country_balance", dtype={"commodityCode": str})
    if p is None:
        return None
    return p.drop_duplicates(["crop", "countryCode", "marketYear", "attribute"], keep="last")


def psd_attr(psd, crop, attribute, country="US"):
    d = psd[(psd.crop == crop) & (psd.attribute == attribute)]
    if country == "WORLD":
        d = d.groupby("marketYear", as_index=False)["value"].sum()
    elif country == "WORLD_EX_CN":
        d = d[d.countryCode != "CH"].groupby("marketYear", as_index=False)["value"].sum()
    else:
        d = d[d.countryCode == country][["marketYear", "value"]]
    return d.set_index("marketYear")["value"].sort_index()  # 1000 metric tons


# ---------------------------------------------------------------- chart builders
def chart_us_production_price(ctx):
    prod, mya = ctx["prod"], ctx["mya"]
    if prod is None or mya is None:
        return None
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
                        subplot_titles=("Production (billion bushels)", "Marketing-year average price ($/bu)"))
    for crop in ("CORN", "SOYBEANS"):
        p = prod[prod.crop == crop]
        m = mya[mya.crop == crop]
        fig.add_bar(x=p.year, y=p.production_bu / 1e9, name=LABEL[crop], marker_color=COLOR[crop],
                    legendgroup=crop, row=1, col=1)
        fig.add_scatter(x=m.year, y=m.mya_price_usd_bu, name=LABEL[crop], line=dict(color=COLOR[crop], width=2),
                        legendgroup=crop, showlegend=False, row=2, col=1)
    fig.update_layout(**{**LAYOUT, "height": 560, "barmode": "group", "bargap": 0.15})
    data = prod.merge(mya, on=["crop", "year"], how="outer")
    return fig, data


def chart_brazil(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09,
                        subplot_titles=("Production, million metric tons", "Harvested area, million acres"))
    rows = []
    for crop in ("CORN", "SOYBEANS"):
        for r, (attr, scale, unit, fmt) in enumerate((("Production", 1 / 1000, "mmt", ".1f"),
                                                      ("Area Harvested", 2.47105 / 1000, "million acres", ".1f")), start=1):
            s = psd_attr(psd, crop, attr, "BR") * scale
            if s.empty:
                continue
            lab = [my_label(y) for y in s.index]
            fig.add_scatter(x=s.index, y=s.values, name=LABEL[crop], line=dict(color=COLOR[crop], width=2),
                            legendgroup=crop, showlegend=r == 1, customdata=lab,
                            hovertemplate=f"{LABEL[crop]} %{{customdata}}: %{{y:{fmt}}} {unit}<extra></extra>", row=r, col=1)
            # The newest year is USDA's current projection for the crop Brazil harvests early next calendar year.
            y, v = s.index[-1], s.values[-1]
            fig.add_scatter(x=[y], y=[v], mode="markers+text", text=[f"{my_label(y)} proj. {v:.0f}"],
                            textposition="middle right", showlegend=False, hoverinfo="skip",
                            marker=dict(**DIAMOND, color=COLOR[crop]), row=r, col=1)
            rows.append(s.rename(f"{crop.lower()}_{'production_mmt' if r == 1 else 'harvested_mil_acres'}"))
    fig.update_layout(**{**LAYOUT, "height": 680})
    fig.update_xaxes(title_text="Marketing year starting (2026 = 2026/27, harvested in Brazil in early 2027)", row=2, col=1)
    fig.update_xaxes(range=[min(r.index.min() for r in rows) - 1, max(r.index.max() for r in rows) + 9])
    return fig, pd.concat(rows, axis=1).reset_index()


def chart_exporters(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn exports", "Soybean exports"), horizontal_spacing=0.08)
    # Color follows the country in both panels (reference palette slots in fixed order), so a
    # country keeps its color whatever its rank. Exporters outside this list fall into "Rest of world".
    country_color = COUNTRY
    out, shown = [], set()
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        d = psd[(psd.crop == crop) & (psd.attribute == "Exports") & (psd.marketYear >= 1990)]
        latest = d.marketYear.max()
        top = [c for c in d[d.marketYear == latest].nlargest(6, "value").countryCode if c in country_color]
        top = sorted(top, key=list(country_color).index)  # same stacking order in both panels, U.S. at the bottom
        piv = d.pivot_table(index="marketYear", columns="countryCode", values="value", aggfunc="sum").fillna(0) / 1000
        piv["Rest of world"] = piv.drop(columns=top).sum(axis=1)
        names = dict(zip(d.countryCode, d.country))
        for c in top + ["Rest of world"]:
            fig.add_scatter(x=piv.index, y=piv[c], stackgroup=crop, name=names.get(c, c),
                            line=dict(width=1, color="#ffffff"), fillcolor=tint(country_color.get(c, GRAY), 0.75),
                            legendgroup=c, showlegend=c not in shown, row=1, col=j)
            shown.add(c)
        out.append(piv[top + ["Rest of world"]].rename(columns=names).assign(crop=crop).reset_index())
    fig.update_layout(**{**LAYOUT, "height": 460})
    fig.update_yaxes(title_text="Million metric tons", row=1, col=1)
    return fig, pd.concat(out)


def week_of_my(d: pd.Series, my: pd.Series) -> pd.Series:
    start = pd.to_datetime(my.astype(int).astype(str) + "-09-01")
    return ((pd.to_datetime(d) - start).dt.days // 7 + 1).clip(lower=1)


def chart_export_pace(ctx):
    esr, psd = ctx["esr"], ctx["psd"]
    if esr is None or psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        e = esr[esr.crop == crop]
        wk = e.groupby(["marketYear", "weekEndingDate"], as_index=False)[["accumulatedExports", "outstandingSales"]].sum()
        wk["commitments"] = wk.accumulatedExports + wk.outstandingSales
        wk["week"] = week_of_my(wk.weekEndingDate, wk.marketYear)
        proj = psd_attr(psd, crop, "Exports", "US") * 1000  # metric tons, latest USDA estimate for each MY
        wk["pct_of_usda"] = 100 * wk.commitments / wk.marketYear.map(proj)
        wk["shipped_pct"] = 100 * wk.accumulatedExports / wk.marketYear.map(proj)
        cur = wk.marketYear.max()
        prior = wk[wk.marketYear.between(cur - 5, cur - 1)]
        avg = prior.groupby("week", as_index=False)[["pct_of_usda", "shipped_pct"]].mean()
        c = wk[wk.marketYear == cur]
        show = j == 1
        fig.add_scatter(x=avg.week, y=avg.pct_of_usda, name="Commitments, prior 5-yr avg", line=dict(color=GRAY, width=2),
                        legendgroup="avg", showlegend=show, row=1, col=j)
        fig.add_scatter(x=avg.week, y=avg.shipped_pct, name="Shipped, prior 5-yr avg",
                        line=dict(color=GRAY, width=2, dash="dot"), legendgroup="avgs", showlegend=show, row=1, col=j)
        fig.add_scatter(x=c.week, y=c.pct_of_usda, name=f"Commitments, {cur}/{str(cur + 1)[-2:]}",
                        line=dict(color=COLOR[crop], width=2.5), row=1, col=j)
        fig.add_scatter(x=c.week, y=c.shipped_pct, name=f"Shipped, {cur}/{str(cur + 1)[-2:]}",
                        line=dict(color=COLOR[crop], width=2.5, dash="dot"), row=1, col=j)
        out.append(wk.assign(crop=crop))
    fig.update_layout(**{**LAYOUT, "height": 460})
    fig.update_yaxes(title_text="% of USDA export estimate for the year", row=1, col=1)
    fig.update_xaxes(title_text="Week of marketing year (Sep 1 = week 1)")
    return fig, pd.concat(out)


def chart_use_shares(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        dom = psd_attr(psd, crop, "Domestic Consumption")
        exp = psd_attr(psd, crop, "Exports")
        total = dom + exp
        second = ("FSI Consumption", "Food, seed and industrial (incl. ethanol)") if crop == "CORN" else ("Crush", "Crush")
        s2 = psd_attr(psd, crop, second[0])
        df = pd.DataFrame({"exports_share": 100 * exp / total, "domestic_share": 100 * s2 / total}).dropna()
        fig.add_scatter(x=df.index, y=df.exports_share, name="Exports", line=dict(color=VIOLET, width=2),
                        legendgroup="x", showlegend=j == 1, row=1, col=j)
        fig.add_scatter(x=df.index, y=df.domestic_share,
                        name="Domestic processing (corn: food, seed and industrial, incl. ethanol; soybeans: crush)",
                        line=dict(color=TEAL, width=2), legendgroup="d", showlegend=j == 1, row=1, col=j)
        out.append(df.assign(crop=crop).reset_index())
    fig.update_layout(**{**LAYOUT, "height": 440})
    fig.update_yaxes(title_text="% of total use", row=1, col=1)
    return fig, pd.concat(out)


def chart_stocks_to_use(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        rows = {}
        for key, label, color in (("WORLD", "World", GRAY), ("WORLD_EX_CN", "World excluding China", TEAL),
                                  ("US", "United States", COUNTRY["US"])):
            es = psd_attr(psd, crop, "Ending Stocks", key)
            use = psd_attr(psd, crop, "Domestic Consumption", key)
            if key == "US":
                use = use + psd_attr(psd, crop, "Exports", "US")
            s = (100 * es / use).loc[2000:]
            rows[label] = s
            fig.add_scatter(x=s.index, y=s.values, name=label, line=dict(color=color, width=2),
                            legendgroup=label, showlegend=j == 1, row=1, col=j)
        out.append(pd.DataFrame(rows).assign(crop=crop).reset_index())
    fig.update_layout(**{**LAYOUT, "height": 440})
    fig.update_yaxes(title_text="Ending stocks, % of use", row=1, col=1)
    return fig, pd.concat(out)


def fit_stu_price(stu: np.ndarray, price: np.ndarray):
    """Fit price = a * STU^b (b < 0) by least squares on ln(price) = ln(a) + b ln(STU).

    The form has both axes as asymptotes: price rises without bound as stocks-to-use goes to zero
    and falls toward zero, never below it, as stocks-to-use grows. Out of sample it matches the
    forms used before (2006-2025, leave-one-out RMSE: corn $0.72 against $0.71 for
    ln(price) = a + b/STU; soybeans $1.79 against $1.77 for a + b ln STU), and neither of those has
    a zero floor. Returns (a, b, r2 in price units, elbow), where elbow is the STU of greatest
    curvature with both axes scaled to the plotted ranges.
    """
    b, ln_a = np.polyfit(np.log(stu), np.log(price), 1)
    a = float(np.exp(ln_a))
    fitted = a * stu ** b
    r2 = 1 - ((price - fitted) ** 2).sum() / ((price - price.mean()) ** 2).sum()
    g = np.linspace(stu.min() - 1, stu.max() + 1, 2001)
    g = g[g > 0]
    f = a * g ** b
    gx, fy = g / (g.max() - g.min()), f / (price.max() - price.min())
    d1 = np.gradient(fy, gx)
    d2 = np.gradient(d1, gx)
    elbow = g[np.argmax(np.abs(d2) / (1 + d1 ** 2) ** 1.5)]
    return a, float(b), r2, elbow


def wasde_current_point(ctx, crop):
    """The newest WASDE projection for a crop: (market year label, start year, flag, report, STU %, price).

    Reads the latest report in the WASDE file, takes the last marketing year in that crop's bushel
    block and, for it, the current month's column. Returns None when the file or a value is missing."""
    w = ctx.get("wasde")
    if w is None or w.empty or "Report_Month" not in w:
        return None
    w = w.assign(rm=pd.to_datetime(w.Report_Month, format="%B %Y", errors="coerce"))
    rm = w.rm.max()
    name = {"CORN": "Corn", "SOYBEANS": "Soybeans"}[crop]
    t = w[(w.rm == rm) & (w.crop == name)]
    if t.empty:
        return None
    t = _wasde_block(t, name).copy()
    t["attr"] = t.attribute.str.replace(r"\s+\d+/$", "", regex=True).str.strip()
    t["fm"] = t.forecast_month.fillna("")
    proj = list(dict.fromkeys(t.MarketYear))[-1]
    g = t[t.MarketYear == proj]
    months = [m for m in dict.fromkeys(g.fm) if m]
    cur = next((m for m in months if m in (rm.strftime("%B"), rm.strftime("%b"))), months[-1] if months else "")
    v = g[(g.fm == "") | (g.fm == cur)].drop_duplicates("attr", keep="last").set_index("attr")["value"].astype(float)
    attrs = list(v.index)
    end, use = _find(attrs, ("ending", "stocks")), _find(attrs, ("use", "total"), ("total", "use"))
    price = _find(attrs, ("farm", "price"), ("price", "$/bu"))
    if not (end and use and price):
        return None
    flag = str(g.ProjEstFlag.dropna().iloc[0]) if g.ProjEstFlag.notna().any() else ""
    return dict(label=proj, year=int(proj[:4]), flag=flag, report=rm.strftime("%B %Y"),
                stu=100 * v[end] / v[use], price=v[price])


def chart_stu_price(ctx):
    psd, mya = ctx["psd"], ctx["mya"]
    if psd is None or mya is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        es = psd_attr(psd, crop, "Ending Stocks")
        use = psd_attr(psd, crop, "Domestic Consumption") + psd_attr(psd, crop, "Exports")
        stu = (100 * es / use).rename("stocks_to_use_pct")
        p = mya[mya.crop == crop].set_index("year")["mya_price_usd_bu"]
        df = pd.concat([stu, p], axis=1).dropna().loc[2006:]
        fig.add_scatter(x=df.stocks_to_use_pct, y=df.mya_price_usd_bu, mode="markers+text",
                        text=[str(y)[-2:] for y in df.index], textposition="top center",
                        marker=dict(size=9, color=COLOR[crop]), name=f"{LABEL[crop]}, NASS final season average",
                        hovertemplate="%{customdata}: %{x:.1f}% stocks-to-use, $%{y:.2f}/bu<extra></extra>",
                        customdata=[f"{y}/{str(y + 1)[-2:]}" for y in df.index], row=1, col=j)
        df = df.assign(source="PSD stocks-to-use; NASS season-average price")
        x, y = df.stocks_to_use_pct.to_numpy(), df.mya_price_usd_bu.to_numpy()
        fit = None
        if len(df) >= 8:
            first, last = df.index.min(), df.index.max()
            span = f"{first}-{str(last)[-2:]}"
            a, b, r2, elbow = fit_stu_price(x, y)
            fit = lambda z, a=a, b=b: a * np.asarray(z, dtype=float) ** b
            name = f"{LABEL[crop]} fit, {span}: price = {a:.2f} × STU^{b:.2f}"
            at = float(np.quantile(x, 0.8))
            note, off = f"R² = {r2:.2f}", (dict(ax=-40, ay=60) if crop == "CORN" else dict(ax=40, ay=60))
            # Draw the curve from near zero so the price-axis asymptote is visible; the y range is capped below.
            g = np.geomspace(0.3, x.max() + 0.5, 400)
            fig.add_scatter(x=g, y=fit(g), mode="lines", line=dict(color=GRAY, width=2), name=name,
                            hovertemplate="Fitted: %{x:.1f}% → $%{y:.2f}/bu<extra></extra>", row=1, col=j)
            fig.add_annotation(x=at, y=float(fit(np.array([at]))[0]), text=note, showarrow=True, arrowhead=0,
                               **off, font=dict(size=12), row=1, col=j)
            df = df.assign(fitted_price=fit(df.stocks_to_use_pct))
        cur = wasde_current_point(ctx, crop)
        if cur and cur["year"] not in df.index:
            mm = cur["report"].split()[0]
            fig.add_scatter(x=[cur["stu"]], y=[cur["price"]], mode="markers",
                            marker=dict(**{**DIAMOND, "size": 16}, color=COLOR[crop]),
                            name="Current marketing year, latest WASDE projection",
                            hovertemplate=(f"{cur['label']} projected ({cur['report']} WASDE): "
                                           "%{x:.1f}% stocks-to-use, $%{y:.2f}/bu<extra></extra>"),
                            legendgroup="proj", showlegend=j == 1, row=1, col=j)
            fig.add_annotation(x=cur["stu"], y=cur["price"], showarrow=True, arrowhead=0, ax=150, ay=-80 if crop == "CORN" else -30,
                               align="left",
                               text=f"<b>{cur['label']} projected</b><br>{mm} WASDE: {cur['stu']:.1f}%, ${cur['price']:.2f}",
                               font=dict(size=12), row=1, col=j)
            row = pd.DataFrame({"stocks_to_use_pct": [cur["stu"]], "mya_price_usd_bu": [cur["price"]],
                                "source": [f"{cur['report']} WASDE projection"]}, index=[cur["year"]])
            if fit is not None:
                row["fitted_price"] = fit(row.stocks_to_use_pct)
            df = pd.concat([df, row])
        top = max(float(np.nanmax(df.mya_price_usd_bu)), float(cur["price"]) if cur else 0.0)
        fig.update_yaxes(range=[0, top * 1.35], row=1, col=j)
        fig.update_xaxes(range=[0, float(np.nanmax(df.stocks_to_use_pct)) + 1], row=1, col=j)
        out.append(df.assign(crop=crop).reset_index(names="marketYear"))
    fig.update_layout(**{**LAYOUT, "hovermode": "closest", "height": 500})
    fig.update_xaxes(title_text="U.S. ending stocks, % of total use")
    fig.update_yaxes(title_text="Marketing-year average price ($/bu)", row=1, col=1)
    return fig, pd.concat(out)

# ---------------------------------------------------------------- added Dec 2026: topics other outlooks cover
BU_PER_1000T = {"CORN": 39.3679 / 1000, "SOYBEANS": 36.7437 / 1000}  # 1,000 t -> million bu
BUAC_PER_TH = {"CORN": 15.9316, "SOYBEANS": 14.8698}                 # t/ha -> bu/acre
ACRES_PER_1000HA = 2.471054 / 1000                                     # 1,000 ha -> million acres
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
EXPORTS_C, DOMPROC_C, FEED_C, OTHER_C = VIOLET, TEAL, ROSE, GRAY


def my_label(y):
    return f"{int(y)}/{str(int(y) + 1)[-2:]}"


def chart_balance_sheet(ctx):
    psd, mya = ctx["psd"], ctx["mya"]
    if psd is None:
        return None
    years = sorted(psd[(psd.countryCode == "US") & (psd.crop == "CORN")].marketYear.unique())[-3:]
    rows = []
    for crop in ("CORN", "SOYBEANS"):
        k = BU_PER_1000T[crop]
        a = {attr: psd_attr(psd, crop, attr) for attr in
             ("Area Harvested", "Yield", "Beginning Stocks", "Production", "Imports", "Total Supply",
              "Feed Dom. Consumption", "FSI Consumption", "Crush", "Domestic Consumption", "Exports", "Ending Stocks")}
        price = mya[mya.crop == crop].set_index("year")["mya_price_usd_bu"] if mya is not None else pd.Series(dtype=float)
        for y in years:
            g = lambda attr: a[attr].get(y, np.nan)
            total_use = g("Domestic Consumption") + g("Exports")
            if crop == "CORN":
                uses = [("Feed and residual", g("Feed Dom. Consumption") * k),
                        ("Food, seed and industrial (incl. ethanol)", g("FSI Consumption") * k)]
            else:
                uses = [("Crush", g("Crush") * k),
                        ("Seed, feed and residual", (g("Domestic Consumption") - g("Crush")) * k)]
            items = ([("Area harvested (million acres)", g("Area Harvested") * ACRES_PER_1000HA),
                      ("Yield (bu/harvested acre)", g("Yield") * BUAC_PER_TH[crop]),
                      ("Beginning stocks", g("Beginning Stocks") * k), ("Production", g("Production") * k),
                      ("Imports", g("Imports") * k), ("Total supply", g("Total Supply") * k)] + uses +
                     [("Exports", g("Exports") * k), ("Total use", total_use * k),
                      ("Ending stocks", g("Ending Stocks") * k),
                      ("Stocks-to-use (%)", 100 * g("Ending Stocks") / total_use),
                      ("Season-average price, NASS ($/bu)", price.get(y, np.nan))])
            for i, (item, v) in enumerate(items):
                rows.append(dict(crop=LABEL[crop], order=i, item=item, marketYear=my_label(y), value=v))
    df = pd.DataFrame(rows)
    fig = make_subplots(rows=1, cols=2, specs=[[{"type": "table"}, {"type": "table"}]],
                        subplot_titles=("Corn (million bushels unless noted)", "Soybeans (million bushels unless noted)"),
                        horizontal_spacing=0.03)
    for j, crop in enumerate(("Corn", "Soybeans"), start=1):
        t = df[df.crop == crop].pivot_table(index=["order", "item"], columns="marketYear", values="value").sort_index()
        fmt = lambda item, v: "" if pd.isna(v) else (f"{v:,.2f}" if "price" in item else
                                                     f"{v:,.1f}" if ("%" in item or "Yield" in item or "acres" in item)
                                                     else f"{v:,.0f}")
        cells = [[it for _, it in t.index]] + [[fmt(it, v) for (_, it), v in t[c].items()] for c in t.columns]
        fig.add_trace(go.Table(header=dict(values=["Item"] + list(t.columns), align=["left", "right"],
                                           fill_color="#f4f4f4", font=dict(size=12, color=INK)),
                               cells=dict(values=cells, align=["left", "right"], height=24, font=dict(size=12, color=INK),
                                          fill_color="white", line_color=GRID), 
                               columnwidth=[2.6, 1, 1, 1]), row=1, col=j)
    fig.update_layout(**{**LAYOUT, "height": 480, "margin": dict(l=10, r=10, t=50, b=10)})
    return fig, df.drop(columns="order")


def chart_use_components(ctx):
    psd, ers = ctx["psd"], ctx["ers_feed"]
    if psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    # Corn: ERS Feed Grains yearbook (million bushels), which separates fuel ethanol from other FSI use.
    if ers is not None:
        e = ers[(ers.commodity == "Corn") & (ers.geography == "United States") & (ers.unit == "Million bushels")
                & (ers.timeperiod.astype(str).str.startswith("Marketing year"))]
        e = e.drop_duplicates(["attribute", "year"], keep="last").pivot(index="year", columns="attribute", values="amount")
        e = e.loc[1990:]
        corn = pd.DataFrame({
            "Ethanol (alcohol for fuel)": e["Alcohol for fuel use"],
            "Feed and residual": e["Feed and residual use"],
            "Other food, seed and industrial": e["Food, alcohol, and industrial use"] + e["Seed use"] - e["Alcohol for fuel use"],
            "Exports": e["Exports"]})
    else:  # fall back to PSD, which has no ethanol split
        k = BU_PER_1000T["CORN"]
        corn = pd.DataFrame({"Feed and residual": psd_attr(psd, "CORN", "Feed Dom. Consumption") * k,
                             "Other food, seed and industrial": psd_attr(psd, "CORN", "FSI Consumption") * k,
                             "Exports": psd_attr(psd, "CORN", "Exports") * k}).loc[1990:]
    k = BU_PER_1000T["SOYBEANS"]
    soy = pd.DataFrame({"Crush": psd_attr(psd, "SOYBEANS", "Crush") * k,
                        "Other food, seed and industrial": (psd_attr(psd, "SOYBEANS", "Domestic Consumption")
                                                            - psd_attr(psd, "SOYBEANS", "Crush")) * k,
                        "Exports": psd_attr(psd, "SOYBEANS", "Exports") * k}).loc[1990:]
    colors = {"Ethanol (alcohol for fuel)": DOMPROC_C, "Crush": DOMPROC_C, "Feed and residual": FEED_C,
              "Other food, seed and industrial": OTHER_C, "Exports": EXPORTS_C}
    shown = set()
    for j, (crop, d) in enumerate((("CORN", corn), ("SOYBEANS", soy)), start=1):
        for c in d.columns:
            name = {"Ethanol (alcohol for fuel)": "Ethanol (corn) or crush (soybeans)",
                    "Crush": "Ethanol (corn) or crush (soybeans)",
                    "Other food, seed and industrial": "Other domestic use"}.get(c, c)
            fig.add_scatter(x=d.index, y=d[c], name=name, line=dict(color=colors[c], width=2),
                            legendgroup=name, showlegend=name not in shown, row=1, col=j)
            shown.add(name)
        out.append(d.assign(crop=crop).reset_index(names="marketYear"))
    fig.update_layout(**{**LAYOUT, "height": 460})
    fig.update_yaxes(title_text="Million bushels", row=1, col=1)
    fig.update_xaxes(title_text="Marketing year")
    return fig, pd.concat(out)


MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
               "October", "November", "December"]


def _decimals(attr, unit, values):
    """One number of decimals per table row, as WASDE prints them."""
    a, u = attr.lower(), str(unit).lower()
    if "$" in u or "price" in a or "dollar" in u:
        return 2
    if "acre" in u or "yield" in a or "percent" in u or u == "%":
        return 1
    vals = [float(v) for v in values if v is not None and not pd.isna(v)]
    return 0 if all(v.is_integer() for v in vals) else 1


def _fmt(v, dec, signed=False):
    if v is None or pd.isna(v):
        return ""
    if signed and round(float(v), dec) == 0:
        return "0"
    return (f"{{:+,.{dec}f}}" if signed else f"{{:,.{dec}f}}").format(v)


def _find(attrs, *keys):
    """First attribute whose lower-case name contains every word group in one of the keys."""
    for k in keys:
        for a in attrs:
            if all(w in a.lower() for w in k):
                return a
    return None


def _wasde_block(t, crop):
    """One commodity's rows from a WASDE U.S. table. Each table stacks blocks (corn: feed grains in
    metric tons, then corn in bushels; soybeans: beans, then oil, then meal). A block ends where an
    (attribute, year, month) key repeats."""
    t = t.sort_values("order")
    seen, block, ids = set(), 0, []
    for k in zip(t.attribute, t.market_year, t.forecast_month.fillna("")):
        if k in seen:
            block, seen = block + 1, set()
        seen.add(k)
        ids.append(block)
    t = t.assign(block=ids)
    if crop == "Corn":  # the bushel block is the one with the ethanol row
        has = t.groupby("block").attribute.apply(lambda a: a.str.contains("Ethanol").any())
        return t[t.block == (has[has].index[0] if has.any() else t.block.max())]
    return t[t.block == 0]


def _wasde_unit(attr):
    a = attr.lower()
    if "area" in a:
        return "million acres"
    if "yield" in a:
        return "bushels per acre"
    if "price" in a or "percent" in a:
        return ""
    return "million bushels"


def chart_wasde_tables(ctx):
    w = ctx.get("wasde")
    if w is None or w.empty or "Report_Month" not in w:
        return chart_balance_sheet(ctx)  # PSD fallback until the WASDE file is first fetched
    w = w.assign(rm=pd.to_datetime(w.Report_Month, format="%B %Y", errors="coerce"))
    rm = w.rm.max()
    L = w[w.rm == rm]
    cur_full, cur_abbr = rm.strftime("%B"), rm.strftime("%b")
    parts, rows_out = [], []
    for crop in ("Corn", "Soybeans"):
        t = L[L.crop == crop]
        if t.empty:
            continue
        t = _wasde_block(t, crop).copy()
        t["attr"] = t.attribute.str.replace(r"\s+\d+/$", "", regex=True).str.strip()
        t["fm"] = t.forecast_month.fillna("")
        years = list(dict.fromkeys(t.MarketYear))
        flags = t.drop_duplicates("MarketYear").set_index("MarketYear")["ProjEstFlag"].fillna("").to_dict()
        proj = years[-1]
        months = [m for m in dict.fromkeys(t[t.MarketYear == proj].fm) if m]
        cur = next((m for m in months if m in (cur_full, cur_abbr)), months[-1] if months else "")
        prior = next((m for m in months if m != cur), None)
        attrs = list(dict.fromkeys(t.attr))
        vals = {}
        for y in years:
            g = t[(t.MarketYear == y) & ((t.fm == "") | (t.fm == cur))]
            vals[y] = g.drop_duplicates("attr", keep="last").set_index("attr")["value"].astype(float)
        prev = None
        if prior:
            prev = t[(t.MarketYear == proj) & (t.fm == prior)].drop_duplicates("attr").set_index("attr")["value"].astype(float)
        end = _find(attrs, ("ending", "stocks"))
        use = _find(attrs, ("use", "total"), ("total", "use"))
        label = "Stocks-to-use, percent"
        if end and use:
            for y in years:
                vals[y] = pd.concat([vals[y], pd.Series({label: 100 * vals[y].get(end, np.nan) / vals[y].get(use, np.nan)})])
            if prev is not None:
                prev = pd.concat([prev, pd.Series({label: 100 * prev.get(end, np.nan) / prev.get(use, np.nan)})])
            attrs.insert(attrs.index(end) + 1, label)
        change = (vals[proj] - prev) if prev is not None else None
        def th_year(y):
            f = flags.get(y, "")
            return f"<th>{html.escape(y)}{(' ' + html.escape(f)) if f else ''}</th>"
        head = "".join(th_year(y) for y in years[:-1])
        if prev is not None:
            head += f"<th>{html.escape(proj)} {html.escape(flags.get(proj, ''))}<br><span class=note>{html.escape(prior[:3])}</span></th>"
        head += f"<th>{html.escape(proj)} {html.escape(flags.get(proj, ''))}<br><span class=note>{html.escape(cur[:3])}</span></th>"
        if change is not None:
            head += "<th>Change</th>"
        body = []
        for a in attrs:
            u = _wasde_unit(a)
            ustr = f' <span class="unit">{u}</span>' if u else ""
            series = [vals[y].get(a, np.nan) for y in years] + ([prev.get(a, np.nan)] if prev is not None else [])
            dec = _decimals(a, u if u else ("$" if "$" in a else ""), series)
            cells = "".join(f"<td>{_fmt(vals[y].get(a, np.nan), dec)}</td>" for y in years[:-1])
            if prev is not None:
                cells += f"<td>{_fmt(prev.get(a, np.nan), dec)}</td>"
            cells += f"<td>{_fmt(vals[proj].get(a, np.nan), dec)}</td>"
            if change is not None:
                cells += f'<td class="chg">{_fmt(change.get(a, np.nan), dec, signed=True)}</td>'
            cls = ' class="computed"' if a == label else (' class="sub"' if "ethanol" in a.lower() else "")
            body.append(f"<tr{cls}><th scope=row>{html.escape(a)}{ustr}</th>{cells}</tr>")
            for y in years:
                rows_out.append(dict(report=rm.strftime("%B %Y"), crop=crop, attribute=a, unit=u, market_year=y,
                                     flag=flags.get(y, ""), value=vals[y].get(a, np.nan),
                                     prior_report_value=(prev.get(a, np.nan) if (prev is not None and y == proj) else np.nan)))
        title = re.sub(r"\s+\d+/$", "", str(t.sub_report_title.iloc[0]))
        cap = f"{crop}" + (f" (from {html.escape(title)})" if title else "")
        parts.append(f'''<div class="bs"><table class="bs">
<caption>{cap}</caption>
<thead><tr><th></th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>''')
    if not parts:
        return chart_balance_sheet(ctx)
    lead = (f'<p class="bsnote"><b>{rm.strftime("%B %Y")} WASDE.</b> Values as published by USDA. The last two '
            f'columns are the projection in the prior and current month\'s reports; Change is the difference. '
            f'Stocks-to-use is computed here as ending stocks divided by total use.</p>')
    return lead + "".join(parts), pd.DataFrame(rows_out)


def car_item(car, crop, item):
    d = car[(car.Commodity == crop) & (car.Item == item)]
    return d.groupby("Year")["Value"].mean().sort_index()


def chart_returns(ctx):
    car = ctx["car"]
    if car is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08, shared_yaxes=True)
    out = []
    for j, crop in enumerate(("Corn", "Soybeans"), start=1):
        op = car_item(car, crop, "Value of production less operating costs")
        tot = car_item(car, crop, "Value of production less total costs listed")
        fig.add_scatter(x=op.index, y=op.values, name="Over operating costs", line=dict(color=VIOLET, width=2),
                        legendgroup="op", showlegend=j == 1, row=1, col=j)
        fig.add_scatter(x=tot.index, y=tot.values, name="Over total costs (incl. land, labor, machinery, overhead)",
                        line=dict(color=TEAL, width=2), legendgroup="tot", showlegend=j == 1, row=1, col=j)
        fig.add_hline(y=0, line=dict(color=LIGHT, width=1), row=1, col=j)
        out.append(pd.DataFrame({"over_operating": op, "over_total_costs": tot}).assign(crop=crop).reset_index(names="year"))
    fig.update_layout(**{**LAYOUT, "height": 440})
    fig.update_yaxes(title_text="$ per planted acre, nominal", row=1, col=1)
    return fig, pd.concat(out)


def chart_breakeven(ctx):
    car, fc = ctx["car"], ctx["car_fc"]
    if car is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for j, crop in enumerate(("Corn", "Soybeans"), start=1):
        yld = car_item(car, crop, "Yield")
        price = car_item(car, crop, "Price")
        tot = car_item(car, crop, "Total, costs listed") / yld
        op = car_item(car, crop, "Total, operating costs") / yld
        show = j == 1
        fig.add_scatter(x=price.index, y=price.values, name="Harvest-time price received",
                        line=dict(color=INK, width=2.5), legendgroup="p", showlegend=show, row=1, col=j)
        fig.add_scatter(x=tot.index, y=tot.values, name="Total costs per bushel (break-even)",
                        line=dict(color=TEAL, width=2), legendgroup="t", showlegend=show, row=1, col=j)
        fig.add_scatter(x=op.index, y=op.values, name="Operating costs per bushel",
                        line=dict(color=VIOLET, width=2), legendgroup="o", showlegend=show, row=1, col=j)
        d = pd.DataFrame({"harvest_price": price, "total_cost_per_bu": tot, "operating_cost_per_bu": op,
                          "yield_bu_per_planted_acre": yld}).assign(crop=crop)
        if fc is not None:
            # Forecast years carry no yield; divide by the 2021-latest average yield and say so.
            f = fc[(fc.Commodity == crop)]
            avg_y = yld.loc[yld.index.max() - 4:].mean()
            for item, col, color in (("Total, costs listed", "t", TEAL), ("Total, operating costs", "o", VIOLET)):
                v = f[f.Item == item].assign(y=lambda x: x.Year.astype(str).str[:4].astype(int))
                if v.empty:
                    continue
                base = (tot if col == "t" else op)
                xs = [base.index.max()] + list(v.y)
                ys = [base.iloc[-1]] + list(v.Value / avg_y)
                fig.add_scatter(x=xs, y=ys, mode="lines+markers", line=dict(color=color, width=2, dash="dot"),
                                name="ERS forecast at recent average yield", legendgroup="fc",
                                showlegend=show and col == "t", row=1, col=j)
                d = pd.concat([d, pd.DataFrame({f"forecast_{'total' if col == 't' else 'operating'}_cost_per_bu":
                                                 list(v.Value / avg_y)}, index=list(v.y)).assign(crop=crop)])
        out.append(d.reset_index(names="year"))
    fig.update_layout(**{**LAYOUT, "height": 460})
    fig.update_yaxes(title_text="$ per bushel, nominal", row=1, col=1)
    return fig, pd.concat(out)


def chart_cost_components(ctx):
    car, fc = ctx["car"], ctx["car_fc"]
    if car is None:
        return None
    items = [("Fertilizer", VIOLET), ("Seed", TEAL), ("Chemicals", RUST),
             ("Total, operating costs", INK)]
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08, shared_yaxes=True)
    out = []
    for j, crop in enumerate(("Corn", "Soybeans"), start=1):
        for item, color in items:
            h = car_item(car, crop, item)
            x, y = list(h.index), list(h.values)
            if fc is not None:
                v = fc[(fc.Commodity == crop) & (fc.Item == item)]
                fx = list(v.Year.astype(str).str[:4].astype(int))
                fig.add_scatter(x=[x[-1]] + fx, y=[y[-1]] + list(v.Value), mode="lines+markers",
                                line=dict(color=color, width=2, dash="dot"), showlegend=False,
                                legendgroup=item, hovertemplate=f"{item}, ERS forecast: %{{y:$,.0f}}<extra></extra>",
                                row=1, col=j)
                out.append(pd.DataFrame({"year": fx, "usd_per_acre": list(v.Value)}).assign(crop=crop, item=item, forecast=True))
            label = "Total operating costs" if item.startswith("Total") else item
            fig.add_scatter(x=x, y=y, name=label, line=dict(color=color, width=2), legendgroup=item,
                            showlegend=j == 1, row=1, col=j)
            out.append(pd.DataFrame({"year": x, "usd_per_acre": y}).assign(crop=crop, item=item, forecast=False))
    fig.update_layout(**{**LAYOUT, "height": 440})
    fig.update_yaxes(title_text="$ per planted acre, nominal", row=1, col=1)
    return fig, pd.concat(out)


def monthly_index(df, value):
    m = df.assign(m=df.month.map({k: i + 1 for i, k in enumerate(MONTHS)})).dropna(subset=["m"])
    m["date"] = pd.to_datetime(dict(year=m.year.astype(int), month=m.m.astype(int), day=1))
    return m.set_index("date")[value]


def chart_price_ratio(ctx):
    mon = ctx["mon"]
    if mon is None:
        return None
    c = monthly_index(mon[mon.crop == "CORN"], "price_usd_bu")
    s = monthly_index(mon[mon.crop == "SOYBEANS"], "price_usd_bu")
    r = (s / c).dropna().sort_index()
    avg = r.mean()
    fig = go.Figure()
    fig.add_scatter(x=r.index, y=r.values, name="Soybean price / corn price", line=dict(color=ACCENT, width=2),
                    hovertemplate="%{x|%b %Y}: %{y:.2f}<extra></extra>")
    fig.add_hline(y=avg, line=dict(color=GRAY, width=1.5, dash="dash"),
                  annotation_text=f"Average since {r.index.min():%Y}: {avg:.2f}", annotation_position="top left")
    fig.update_layout(**{**LAYOUT, "showlegend": False}, yaxis_title="Ratio of prices received ($/bu ÷ $/bu)")
    return fig, pd.DataFrame({"corn": c, "soybeans": s, "soy_corn_ratio": r}).dropna().reset_index(names="month")


# ---- Acreage response: soybean/corn planted-acre ratio against price ratios.
def _acre_ratio(ctx):
    a = ctx.get("acres")
    if a is None or a.empty:
        return None
    w = a.pivot_table(index="year", columns="crop", values="planted_acres")
    if not {"CORN", "SOYBEANS"} <= set(w.columns):
        return None
    return (w.SOYBEANS / w.CORN).dropna().rename("acre_ratio")


def _acre_scatter(pts, xtitle, hover_x, current=None):
    """pts: DataFrame with year (planting year), x and y. current: (x, label) for a vertical line."""
    pts = pts[pts.year >= 2000].sort_values("year")
    latest = pts.year.max()
    old, new = pts[pts.year < latest], pts[pts.year == latest]
    fig = go.Figure()
    fig.add_scatter(x=old.x, y=old.y, mode="markers+text", text=old.year.astype(str), textposition="top center",
                    textfont=dict(size=10, color=INK2), marker=dict(size=9, color=ACCENT, line=dict(color="white", width=1)),
                    name="Planting year", customdata=old.year,
                    hovertemplate=f"%{{customdata}}: {hover_x} %{{x:.2f}}, acre ratio %{{y:.2f}}<extra></extra>")
    fig.add_scatter(x=new.x, y=new.y, mode="markers+text", text=new.year.astype(str), textposition="top center",
                    textfont=dict(size=12, color="#222"),
                    marker=dict(**{**DIAMOND, "size": 16}, color=ACCENT),
                    name=f"Latest year ({latest})", customdata=new.year,
                    hovertemplate=f"%{{customdata}}: {hover_x} %{{x:.2f}}, acre ratio %{{y:.2f}}<extra></extra>")
    if len(pts) >= 5:  # least-squares line, to read the slope; no forecast is drawn from it
        b, a0 = np.polyfit(pts.x, pts.y, 1)
        r2 = np.corrcoef(pts.x, pts.y)[0, 1] ** 2
        xs = np.linspace(pts.x.min(), pts.x.max(), 20)
        fig.add_scatter(x=xs, y=a0 + b * xs, mode="lines", line=dict(color=GRAY, width=1.5, dash="dash"),
                        name=f"Fit {pts.year.min()} to {latest}: slope {b:.2f}, R² {r2:.2f}", hoverinfo="skip")
    if current and len(current) > 2 and current[2] is not None:  # projected point: x and the acreage forecast
        fig.add_scatter(x=[current[0]], y=[current[2]], mode="markers+text", text=[current[3]],
                        textposition="bottom center", textfont=dict(size=12, color="#222"),
                        marker=dict(size=16, symbol="diamond-open", color=ACCENT, line=dict(width=3)),
                        name=current[1], hovertemplate=f"{current[1]}<br>acre ratio %{{y:.2f}}<extra></extra>")
    elif current:
        fig.add_vline(x=current[0], line=dict(color=GRAY, width=1.5, dash="dot"),
                      annotation_text=current[1], annotation_position="bottom right", annotation_font_size=11)
    fig.update_layout(**{**LAYOUT, "hovermode": "closest", "height": 480}, xaxis_title=xtitle,
                      yaxis_title="Soybean ÷ corn planted acres")
    return fig


def _projected_acre_ratio(ctx, year):
    """Soybean ÷ corn acre ratio for a planting year not yet on the chart: NASS acres if published
    (Prospective Plantings onward), else the acreage system's forecast. Returns (ratio, source) or None."""
    a = ctx.get("acres")
    if a is not None and not a.empty:
        w = a.pivot_table(index="year", columns="crop", values="planted_acres")
        if year in w.index and {"CORN", "SOYBEANS"} <= set(w.columns) and w.loc[year, ["CORN", "SOYBEANS"]].notna().all():
            return float(w.loc[year, "SOYBEANS"] / w.loc[year, "CORN"]), "NASS acres"
    m = acreage_system(ctx)
    if m and m["T"] == year:
        return m["res"]["SOYBEANS"]["fc"] / m["res"]["CORN"]["fc"], "acreage-system forecast"
    return None


def chart_planted_acres(ctx):
    a = ctx.get("acres")
    if a is None or a.empty:
        return None
    w = a[a.crop.isin(["CORN", "SOYBEANS"])].pivot_table(index="year", columns="crop", values="planted_acres") / 1e6
    w = w.dropna().iloc[-20:]
    if w.empty:
        return None
    fig = go.Figure()
    for crop, name in (("CORN", "Corn"), ("SOYBEANS", "Soybeans")):
        fig.add_scatter(x=w.index, y=w[crop], name=name, mode="lines+markers", line=dict(color=COLOR[crop], width=2),
                        marker=dict(size=6), hovertemplate=f"{name} %{{x}}: %{{y:.1f}} million acres<extra></extra>")
    out = w.reset_index().rename(columns={"CORN": "corn_mil_acres", "SOYBEANS": "soybean_mil_acres"})
    m = acreage_system(ctx)
    if m and m["T"] > w.index.max():
        for crop, name in (("CORN", "Corn"), ("SOYBEANS", "Soybeans")):
            r = m["res"][crop]
            fig.add_scatter(x=[m["T"]], y=[r["fc"]], mode="markers", name=f"{name} {m['T']} forecast", showlegend=False,
                            marker=dict(size=14, symbol="diamond-open", color=COLOR[crop], line=dict(width=2.5)),
                            hovertemplate=f"{name} {m['T']} forecast: %{{y:.1f}} million acres "
                                          f"(95% interval {r['lo']:.1f} to {r['hi']:.1f})<extra></extra>")
        out = pd.concat([out.assign(kind="NASS final"),
                         pd.DataFrame([dict(year=m["T"], corn_mil_acres=m["res"]["CORN"]["fc"],
                                            soybean_mil_acres=m["res"]["SOYBEANS"]["fc"], kind=f"{m['best']} forecast")])])
    fig.update_layout(**LAYOUT, yaxis_title="Million acres planted")
    fig.update_xaxes(dtick=2)
    return fig, out


def chart_acres_mya(ctx):
    ar, mya = _acre_ratio(ctx), ctx["mya"]
    if ar is None or mya is None:
        return None
    m = mya.pivot_table(index="year", columns="crop", values="mya_price_usd_bu")
    pr = (m.SOYBEANS / m.CORN).rename("price_ratio")
    pr.index = pr.index + 1  # marketing year t/t+1 prices, set against acres planted in t+1
    pts = pd.concat([ar, pr], axis=1).dropna().reset_index(names="year").rename(columns={"price_ratio": "x", "acre_ratio": "y"})
    if pts.empty:
        return None
    cur = None
    c, s = wasde_current_point(ctx, "CORN"), wasde_current_point(ctx, "SOYBEANS")
    if c and s and c["label"] == s["label"]:
        x = s["price"] / c["price"]
        py = c["year"] + 1
        proj = _projected_acre_ratio(ctx, py)
        if proj:
            cur = (x, f"{py} projected: {c['label']} WASDE price ratio ({c['report']}) {x:.2f}, acre ratio "
                      f"{proj[0]:.2f} from the {proj[1]}", proj[0], f"{py} proj.")
        else:
            cur = (x, f"{c['label']} WASDE projection ({c['report']}): {x:.2f}")
    fig = _acre_scatter(pts, "Soybean ÷ corn season-average price received, prior marketing year",
                        "prior-year price ratio", cur)
    data = pts.rename(columns={"year": "planting_year", "x": "prior_my_price_ratio", "y": "soy_corn_acre_ratio"})
    return fig, data


def chart_acres_futures(ctx):
    ar, f = _acre_ratio(ctx), ctx.get("bcf")
    if ar is None or f is None or f.empty:
        return None
    f = f.set_index("year")
    pts = pd.concat([ar, f.soy_corn_ratio.rename("x")], axis=1).dropna().reset_index(names="year").rename(columns={"acre_ratio": "y"})
    if pts.empty:
        return None
    cur = None
    later = f[~f.index.isin(pts.year)]
    if len(later):
        y, r = later.index.max(), later.loc[later.index.max()]
        what = f"close of {r.through}" if r.window == "latest close" else f"Jan 1 to {r.through} average"
        proj = _projected_acre_ratio(ctx, int(y))
        if proj:
            cur = (r.soy_corn_ratio, f"{y} projected: {y} contracts, {what}, ratio {r.soy_corn_ratio:.2f}; acre "
                                     f"ratio {proj[0]:.2f} from the {proj[1]}", proj[0], f"{y} proj.")
        else:
            cur = (r.soy_corn_ratio, f"{y} contracts, {what}: {r.soy_corn_ratio:.2f}")
    fig = _acre_scatter(pts, "November soybean ÷ December corn futures, average Jan 1 to Mar 1 of the planting year",
                        "new-crop futures ratio", cur)
    data = pts.merge(f.reset_index(), on="year", how="left").rename(columns={"y": "soy_corn_acre_ratio", "x": "futures_ratio"})
    keep = ["year", "soy_corn_acre_ratio", "futures_ratio", "window", "through", "days"]  # ratios only, no futures quotes
    return fig, data[[c for c in keep if c in data.columns]]


# ---- Acreage system: corn, soybean and wheat planted acres on last year's acres and pre-planting futures.
ACRE_CROPS = [("CORN", "Corn"), ("SOYBEANS", "Soybeans"), ("WHEAT", "Wheat")]


def acreage_models(ctx):
    """All acreage specifications, scored out of sample (src/acreage.py); cached in ctx."""
    if "acre_models" not in ctx:
        import acreage
        try:
            ctx["acre_models"] = acreage.run(ctx)
        except Exception as e:
            print(f"acreage models: {e!r}")
            ctx["acre_models"] = None
    return ctx["acre_models"]


def acreage_system(ctx):
    """The headline forecast (M6, the share model; the best single model if M6 is missing), in the form
    the acreage scatters read: {T, res: {crop: {fc, lo, hi}}}."""
    r = acreage_models(ctx)
    if r is None:
        return None
    m = r["models"][r.get("head", r["best"])]
    return dict(T=r["T"], best=m["key"], name=m["name"],
                res={c: dict(fc=float(m["fc"][c][0]), lo=float(m["fc"][c][1]), hi=float(m["fc"][c][2]))
                     for c, _ in ACRE_CROPS})


def wasde_planted(ctx, year):
    """Planted area (million acres) in the newest WASDE for the marketing year that starts in `year`
    (2027 -> 2027/28, the crop planted in 2027): {crop: (value, report month)}, empty where absent."""
    w = ctx.get("wasde")
    out = {}
    if w is None or w.empty or "Report_Month" not in w:
        return out
    w = w.assign(rm=pd.to_datetime(w.Report_Month, format="%B %Y", errors="coerce"))
    my = f"{year}/{(year + 1) % 100:02d}"
    for crop, name in (("CORN", "Corn"), ("SOYBEANS", "Soybeans"), ("WHEAT", "Wheat")):
        for rm in sorted(w.rm.dropna().unique(), reverse=True):
            t = w[(w.rm == rm) & (w.crop == name)]
            if t.empty:
                continue
            t = _wasde_block(t, name)
            v = t[(t.MarketYear == my) & t.attribute.str.startswith("Area Planted")].sort_values("order")
            if not v.empty:
                out[crop] = (float(v.value.iloc[-1]), pd.Timestamp(rm).strftime("%B %Y"))
            break  # only the newest report that carries this crop
    return out


def _stars(b, se, df):
    from scipy import stats
    if se is None or not np.isfinite(se) or se == 0:
        return ""
    p = 2 * stats.t.sf(abs(b / se), df)
    return "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.10 else ""


def chart_acreage_model(ctx):
    """Forecast comparison: every specification's out-of-sample error and next-year forecast."""
    r = acreage_models(ctx)
    if r is None:
        return None
    import acreage
    T, best, rm = r["T"], r["best"], r["rmse"]
    f0, f1 = r["oos"]
    crops = [c for c, _ in ACRE_CROPS]
    head = ("<tr><th rowspan=2></th><th colspan=3>Out-of-sample error, " + f"{f0}-{f1}" +
            " (RMSE, million acres)</th><th colspan=3>" + f"{T}" + " forecast (million acres)</th></tr><tr>" +
            "".join(f"<th>{lab}</th>" for _, lab in ACRE_CROPS) * 2 + "</tr>")
    body, rows = [], []
    num = lambda v: "" if v is None or not np.isfinite(v) else f"{v:.2f}"
    ens = r.get("ens")
    head_key = r.get("head", best)
    for k, m in list(r["models"].items()) + ([("ENS", ens)] if ens else []):
        cls = " class=fc" if k == head_key else ""
        lab = (html.escape(m["name"]) if k == "ENS" else f"{k}. {html.escape(m['name'])}") + \
            (" (headline)" if k == head_key else "")
        fc = "".join(f"<td>{m['fc'][c][0]:.1f}<br><span class=note>{m['fc'][c][1]:.1f} to {m['fc'][c][2]:.1f}</span></td>"
                     for c in crops)
        body.append(f"<tr{cls}><th scope=row>{lab}</th>" + "".join(f"<td>{num(m['rmse'][c])}</td>" for c in crops) + fc + "</tr>")
        rows += [dict(model=k, name=m["name"], crop=cl, oos_rmse=m["rmse"][c], forecast=m["fc"][c][0],
                      low95=m["fc"][c][1], high95=m["fc"][c][2]) for c, cl in ACRE_CROPS]
    P = r["P"]
    now = lambda col: {c: P.at[T, f"{col}_{c}"] for c in crops if T in P.index and np.isfinite(P.at[T, f"{col}_{c}"])}
    wp = wasde_planted(ctx, T)
    my = f"{T}/{(T + 1) % 100:02d}"

    def err_cell(k, c):
        v, n = rm[k][c] if k in rm else (np.nan, 0)
        return f"<td>{num(v)}" + (f"<br><span class=note>{n} years</span>" if 0 < n < r["n_oos"] else "") + "</td>"

    # Benchmarks in the order they are released for the coming crop; each stays blank until it is out.
    bench = [("naive", f"Last year's acres ({T - 1} final)", {c: r["last"][c] for c in crops}, ""),
             ("baseline", f"USDA baseline, projections to {T + 9} (November)", now("BL"), f"November {T - 1}"),
             ("pp", "NASS Prospective Plantings (March 31)", now("PP"), f"March 31, {T}"),
             ("wasde", f"USDA WASDE, {my} planted (May)", {c: wp[c][0] for c in wp}, f"May {T} WASDE")]
    body.append(f'<tr><th scope=row colspan=7 class=grp>Benchmarks, in order of release</th></tr>')
    for k, lab, fc, due in bench:
        errs = "".join(err_cell(k, c) for c in crops) if k in rm else "<td colspan=3><span class=note>No history kept</span></td>"
        body.append(f"<tr class=computed><th scope=row>{lab}</th>{errs}" +
                    "".join(f"<td>{fc[c]:.1f}</td>" if c in fc else f"<td><span class=note>Due {due}</span></td>"
                            for c in crops) + "</tr>")
        rows += [dict(model=k, name=lab, crop=cl, oos_rmse=rm[k][c][0] if k in rm else None, forecast=fc.get(c))
                 for c, cl in ACRE_CROPS]
    h = r["models"][head_key]
    body.append(f"<tr class=fc><th scope=row>Headline: change from {T - 1} (million acres)</th><td colspan=3></td>" +
                "".join(f"<td>{h['fc'][c][0] - r['last'][c]:+.1f}</td>" for c in crops) + "</tr>")
    ww = next((m["ww_note"] for m in r["models"].values() if m.get("ww_note")), None)
    wsplit, hw = "", r["models"].get(best, {})
    if "_WW" in hw.get("fc", {}):
        wsplit = (f" In {best}, {T} wheat is {hw['fc']['_WW']:.1f} million acres of winter wheat, from the "
                  f"{ww}, plus {hw['fc']['_SW']:.1f} of spring and durum.")
    prices = P.loc[T]
    note = (f"<p class=bsnote>Each model is re-estimated for every year from {f0} to {f1} on earlier years only "
            f"({r['hist'][0]} onward) and forecasts that year from February information; the error is the root "
            f"mean squared miss against NASS final planted acres ({r['n_oos']} years). The headline is M6. The ensemble "
            f"is a simple average of the six models' forecasts, scored the same way from the average of their "
            f"out-of-sample forecasts each year. Ranges are 95% prediction intervals (for the ridge model, M6 and the "
            f"ensemble, the forecast plus or minus 1.96 times its out-of-sample error). Benchmark errors use the "
            f"same years: the USDA baseline is scored with the vintage released for each crop (full February "
            f"release for past years, November early release for the newest), and Prospective Plantings is a "
            f"March farmer survey, so it uses information no model here has. The {T} forecasts use "
            f"{T - 1} acres and the {T} December corn, November soybean and July wheat contracts ({r['basis']}), "
            f"with July wheat's August 15 to September 14, {T - 1} average." + wsplit + "</p>")
    table = (f'<div class="bs"><table class="bs"><caption>Planted acres: {T} forecasts and out-of-sample '
             f'accuracy of six specifications and their average</caption><thead>{head}</thead><tbody>' + "".join(body) +
             "</tbody></table></div>" + note)
    return table, pd.DataFrame(rows)


def chart_acreage_coefs(ctx):
    """Coefficients of the headline specification, with stars; ridge estimates in brackets."""
    r = acreage_models(ctx)
    if r is None:
        return None
    import acreage
    best = r["best"]
    ols_key = "M4" if best == "M5" else best
    m = r["models"].get(ols_key)
    rid = r["models"].get("M5") if ols_key == "M4" else None
    if m is None:
        return None
    eqs = list(m["eqs"])
    regs = list(dict.fromkeys(x for e in eqs for x in m["eqs"][e]["regs"]))
    log = m["log"]
    def lab(x):
        t = acreage.LABEL[x]
        if not log or x in acreage.LOGGED:
            return t
        return "Log of " + (t if t.split()[0] in ("December", "November", "July") else t[0].lower() + t[1:])
    head = "".join(f"<th>{acreage.EQ_LABEL[e]}</th>" for e in eqs)
    body, rows = [], []
    for x in regs:
        cells = []
        for e in eqs:
            q = m["eqs"][e]
            if x not in q["regs"]:
                cells.append("<td></td>")
                continue
            i = q["regs"].index(x)
            b, se = q["b"][i], q["se"][i]
            rr = f"<br><span class=note>[{rid['eqs'][e]['b'][i]:,.3f}]</span>" if rid else ""
            cells.append(f"<td>{b:,.3f}{_stars(b, se, q['n'] - q['k'])}<br><span class=note>({se:,.3f})</span>{rr}</td>")
            rows.append(dict(model=ols_key, equation=acreage.EQ_LABEL[e], term=lab(x), coef=b, se=se,
                             ridge=rid["eqs"][e]["b"][i] if rid else None))
        body.append(f"<tr><th scope=row>{html.escape(lab(x))}</th>{''.join(cells)}</tr>")
    stat = lambda name, fn: f"<tr class=computed><th scope=row>{name}</th>" + "".join(
        f"<td>{fn(m['eqs'][e])}</td>" for e in eqs) + "</tr>"
    body.append(stat("R²", lambda q: f"{q['r2']:.2f}"))
    body.append(stat("Residual standard error" + (" (log or logit points)" if ols_key == "M6" else " (log points)" if log
                                                 else " (million acres)"), lambda q: f"{q['s']:.3f}"))
    body.append(stat("Years", lambda q: f"{q['first']}-{q['last']} (n = {q['n']})"))
    if rid:
        body.append(f"<tr class=computed><th scope=row>Ridge penalty (standardized), chosen by leave-one-out</th>" +
                    "".join(f"<td>{rid['eqs'][e]['lam']:.3g}</td>" for e in eqs) + "</tr>")
    note = ("<p class=bsnote>Least-squares estimates; standard errors in parentheses; *, ** and *** mark "
            "significance at the 10%, 5% and 1% levels (two-sided t test)." +
            (" Ridge estimates of the same equations in brackets." if rid else "") +
            (" Acres and prices are in logs, so a price coefficient is an elasticity: the percent change in "
             "acres for a 1% change in that price, holding the others fixed." if log else "") + "</p>")
    title = f"{ols_key}. {html.escape(m['name'])}"
    table = (f'<div class="bs"><table class="bs"><caption>{title}</caption><thead><tr><th></th>{head}</tr></thead>'
             f"<tbody>{''.join(body)}</tbody></table></div>" + note)
    for k, mm in r["models"].items():  # every model's coefficients go in the CSV
        if k in (ols_key, "M5"):
            continue
        for e, q in mm["eqs"].items():
            for i, x in enumerate(q["regs"]):
                rows.append(dict(model=k, equation=acreage.EQ_LABEL[e], term=acreage.LABEL[x], coef=q["b"][i], se=q["se"][i]))
    return table, pd.DataFrame(rows)


def chart_nearby(ctx):
    d = ctx.get("near")
    if d is None or d.empty:
        return None
    d = d.assign(date=pd.to_datetime(d.date))
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    for i, (crop, key) in enumerate((("Corn", "CORN"), ("Soybeans", "SOYBEANS")), start=1):
        s = d[d.crop == crop].sort_values("date")
        fig.add_scatter(x=s.date, y=s.close, name=crop, line=dict(color=COLOR[key], width=2), showlegend=False,
                        hovertemplate=f"{crop} %{{x|%b %d, %Y}}: %{{y:,.2f}}<extra></extra>", row=1, col=i)
    fig.update_layout(**{**LAYOUT, "hovermode": "closest"})
    fig.update_yaxes(title_text="Cents per bushel", row=1, col=1)
    return fig, d.assign(date=d.date.dt.date)


def chart_indiana_cash(ctx):
    """Daily Indiana spot cash bids, average across country-elevator regions, last 252 report days."""
    d = ctx["bids"]
    if d is None or d.empty:
        return None
    dc = _date_col(d)
    com = _col(d, "commodity", "class")
    sec = _col(d, "section")
    if sec:  # drop the report header rows
        d = d[d[sec].astype("string").str.contains("detail", case=False, na=False)]
    cur = _col(d, "current")
    if cur and d[cur].notna().any():  # spot bids only
        d = d[d[cur].astype("string").str.lower() == "yes"]
    d = d.assign(date=pd.to_datetime(d[dc], errors="coerce"), cash=_value(d, "price"))
    punit = _col(d, "price_unit")
    if punit:  # a few files quote cents
        cents = d[punit].astype("string").str.contains("¢", regex=False, na=False)
        d.loc[cents, "cash"] = d.loc[cents, "cash"] / 100
    deliv = _col(d, "delivery_point", "delivery_period", "delivery")
    if deliv and d[deliv].notna().any():
        d = d[d[deliv] == d[deliv].mode().iloc[0]]  # country elevators, the report's most common line
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn", "Soybeans"), horizontal_spacing=0.08)
    out = []
    for i, (crop, pat) in enumerate((("CORN", "corn"), ("SOYBEANS", "soybean")), start=1):
        s = d[d[com].astype(str).str.lower().str.contains(pat)].groupby("date")["cash"].mean().dropna().sort_index()
        s = s.iloc[-252:]
        if s.empty:
            continue
        fig.add_scatter(x=s.index, y=s.values, name=LABEL[crop], line=dict(color=COLOR[crop], width=2), showlegend=False,
                        hovertemplate=f"{LABEL[crop]} %{{x|%b %d, %Y}}: $%{{y:,.2f}}/bu<extra></extra>", row=1, col=i)
        out.append(s.rename("cash_usd_bu").reset_index().assign(crop=LABEL[crop]))
    if not out:
        return None
    fig.update_layout(**{**LAYOUT, "hovermode": "closest"})
    fig.update_yaxes(title_text="Dollars per bushel", row=1, col=1)
    o = pd.concat(out)
    return fig, o.assign(date=o.date.dt.date)


def chart_diesel(ctx):
    d = ctx.get("diesel")
    if d is None or d.empty:
        return None
    d = d.assign(week_of=pd.to_datetime(d.week_of)).sort_values("week_of")
    d = d[d.week_of >= d.week_of.max() - pd.DateOffset(years=5)]
    fig = go.Figure()
    fig.add_scatter(x=d.week_of, y=d.usd_per_gal, name="Retail diesel", line=dict(color=ACCENT, width=2),
                    showlegend=False, hovertemplate="Week of %{x|%b %d, %Y}: $%{y:,.3f}/gal<extra></extra>")
    last = d.iloc[-1]
    fig.add_scatter(x=[last.week_of], y=[last.usd_per_gal], mode="markers", marker=dict(color=ACCENT, **DIAMOND),
                    name="Latest", showlegend=False,
                    hovertemplate="Latest, week of %{x|%b %d, %Y}: $%{y:,.3f}/gal<extra></extra>")
    fig.update_layout(**{**LAYOUT, "hovermode": "closest"}, yaxis_title="Dollars per gallon")
    return fig, d.assign(week_of=d.week_of.dt.date)


FERT_COLOR = {"Anhydrous ammonia": "#3D6BB3", "Urea": RUST, "UAN 28%": TEAL, "UAN 32%": VIOLET,
              "DAP": ROSE, "MAP": "#2E7D4F", "Potash": "#B58500", "TSP": VIOLET}  # TSP only in the World Bank chart
WB_COLORS = {"Urea": FERT_COLOR["Urea"], "DAP": FERT_COLOR["DAP"], "TSP": FERT_COLOR["TSP"],
             "Potassium chloride (potash)": FERT_COLOR["Potash"]}


def chart_world_fertilizer(ctx):
    d = ctx.get("wbfert")
    if d is None or d.empty:
        return None
    d = d.assign(date=pd.to_datetime(d.month)).query("date >= '2019-01-01'")
    fig = go.Figure()
    for name, color in WB_COLORS.items():
        s = d[d["product"] == name].sort_values("date")
        if not s.empty:
            fig.add_scatter(x=s.date, y=s.usd_per_mt, name=name, line=dict(color=color, width=2),
                            hovertemplate=f"{name} %{{x|%b %Y}}: $%{{y:,.0f}}/mt<extra></extra>")
    fig.update_layout(**LAYOUT, yaxis_title="US$ per metric ton")
    return fig, d.drop(columns="date")


# ---- MyMarketNews helpers: AMS report layouts are read defensively and logged by the fetcher.
def _col(df, *names):
    low = {c.lower().replace(" ", "_"): c for c in df.columns}
    for n in names:
        if n in low:
            return low[n]
    return None


def _date_col(df):
    return _col(df, "report_date", "report_begin_date", "published_date", "report_end_date")


def _value(df, word):
    """Mean of the avg column for `word` (price/basis), else the mean of its min and max columns."""
    # Only the level columns: AMS also ships "<word> Min Change", "... Futures Month" and
    # "... Direction", and averaging a day-over-day change into the level halves it and adds spikes.
    skip = ("change", "direction", "month", "year_ago", "unit")
    cols = [c for c in df.columns if word in c.lower() and not any(k in c.lower() for k in skip)]
    avg = [c for c in cols if "avg" in c.lower()]
    use = avg or [c for c in cols if "min" in c.lower() or "max" in c.lower()] or cols
    return df[use].apply(pd.to_numeric, errors="coerce").mean(axis=1)


# (match in the product name, legend name, color). MAP is the dry 11-52-0 product and potash the
# red 0-0-60, the products the report quotes in every issue.
FERT_ORDER = [(k, n, FERT_COLOR[n]) for k, n in (("anhydrous", "Anhydrous ammonia"), ("urea", "Urea"),
              ("28-0-0", "UAN 28%"), ("32-0-0", "UAN 32%"), ("18-46-0", "DAP"), ("11-52-0", "MAP"), ("0-0-60", "Potash"))]


def chart_fertilizer(ctx):
    d = ctx["fert"]
    if d is None or d.empty:
        return None
    sec = _col(d, "section")
    if sec:  # drop the report header rows, which carry no product or price
        d = d[d[sec].astype("string").str.contains("price", case=False, na=False)]
    unit = _col(d, "price_unit")
    if unit:
        d = d[d[unit].astype("string").str.contains("ton", case=False, na=False)]
    dc = _date_col(d)
    names = [c for c in ("commod", "commodity", "class", "variety", "product", "grade", "item", "description")
             if c in d.columns]
    label = d[names].astype("string").fillna("").agg(" ".join, axis=1).str.lower()
    d = d.assign(date=pd.to_datetime(d[dc], errors="coerce"), price=_value(d, "price"), label=label)
    fig, out = go.Figure(), []
    for key, name, color in FERT_ORDER:
        hit = d.label.str.contains(key, regex=False)
        s = d[hit].groupby("date")["price"].mean().dropna().sort_index()
        if s.empty:
            continue
        fig.add_scatter(x=s.index, y=s.values, name=name, line=dict(color=color, width=2),
                        hovertemplate=f"{name}: %{{y:$,.0f}}/ton<extra></extra>")
        out.append(s.rename("usd_per_ton").reset_index().assign(product=name))
    if not out:
        return None
    fig.update_layout(**LAYOUT, yaxis_title="$ per ton, Illinois retail average")
    return fig, pd.concat(out)


def _july_ref(dt):
    """Year of the July contract a cash bid on this date is measured against: the following July,
    rolling to next year's July once the current July contract expires (mid-July)."""
    return dt.year + 1 if (dt.month > 7 or (dt.month == 7 and dt.day >= 15)) else dt.year


def chart_basis(ctx):
    d = ctx["bids"]
    if d is None or d.empty:
        return None
    dc = _date_col(d)
    com = _col(d, "commodity", "class")
    sec = _col(d, "section")
    if sec:  # drop the report header rows
        d = d[d[sec].astype("string").str.contains("detail", case=False, na=False)]
    cur = _col(d, "current")
    if cur and d[cur].notna().any():  # spot bids only; "No" rows are forward and new-crop bids
        d = d[d[cur].astype("string").str.lower() == "yes"]
    d = d.assign(date=pd.to_datetime(d[dc], errors="coerce"), basis=_value(d, "basis"), cash=_value(d, "price"))
    unit = _col(d, "basis_unit")
    in_dollars = bool(unit) and d[unit].astype("string").str.contains("$", regex=False, na=False).any()
    punit = _col(d, "price_unit")
    if punit:  # cash bids in $/bu; a few files quote cents
        cents = d[punit].astype("string").str.contains("¢", regex=False, na=False)
        d.loc[cents, "cash"] = d.loc[cents, "cash"] / 100
    deliv = _col(d, "delivery_point", "delivery_period", "delivery")
    if deliv and d[deliv].notna().any():
        d = d[d[deliv] == d[deliv].mode().iloc[0]]  # the nearby cash bid, the report's most common line
    jul = ctx.get("july")
    has_jul = jul is not None and not jul.empty
    rows = 2 if has_jul else 1
    fig = make_subplots(rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.09,
                        subplot_titles=("Against the nearby futures contract each elevator quotes (rolls month to month)",
                                        "Against the following July futures contract")[:rows])
    out = []
    for crop, pat in (("CORN", "corn"), ("SOYBEANS", "soybean")):
        g = d[d[com].astype(str).str.lower().str.contains(pat)]
        s = g.groupby("date")["basis"].mean().dropna().sort_index()
        if s.empty:
            continue
        if in_dollars:  # AMS reports basis in cents per bushel; convert if a file ever uses dollars
            s = s * 100
        fig.add_scatter(x=s.index, y=s.values, name=LABEL[crop], line=dict(color=COLOR[crop], width=1.8),
                        legendgroup=crop, hovertemplate=f"{LABEL[crop]} %{{x|%b %d, %Y}}: %{{y:.0f}}¢ (nearby)<extra></extra>",
                        row=1, col=1)
        o = s.rename("basis_nearby_cents").to_frame()
        if has_jul:
            cash = g.groupby("date")["cash"].mean().dropna().sort_index()
            j = jul[jul.crop == LABEL[crop]].assign(date=lambda x: pd.to_datetime(x.date))
            c = cash.rename("cash").reset_index().assign(contract_year=lambda x: x.date.map(_july_ref))
            parts = []
            for y, cc in c.groupby("contract_year"):
                jj = j[j.contract_year == y][["date", "close"]].sort_values("date")
                if jj.empty:
                    continue
                m = pd.merge_asof(cc.sort_values("date"), jj, on="date", direction="backward", tolerance=pd.Timedelta(0))  # same-day close only
                parts.append(m)
            if parts:
                m = pd.concat(parts).dropna(subset=["close"]).sort_values("date")
                m["basis_july_cents"] = m.cash * 100 - m.close
                fig.add_scatter(x=m.date, y=m.basis_july_cents, name=LABEL[crop], line=dict(color=COLOR[crop], width=1.8),
                                legendgroup=crop, showlegend=False,
                                customdata=m.contract_year,
                                hovertemplate=f"{LABEL[crop]} %{{x|%b %d, %Y}}: %{{y:.0f}}¢ (July %{{customdata}})<extra></extra>",
                                row=2, col=1)
                o = o.join(m.set_index("date")[["contract_year", "basis_july_cents"]]  # basis only, no futures quotes
                           .rename(columns={"contract_year": "july_contract"}),
                           how="outer")
        out.append(o.reset_index(names="date").assign(crop=crop))
    if not out:
        return None
    for r in range(1, rows + 1):
        fig.add_hline(y=0, line=dict(color=LIGHT, width=1), row=r, col=1)
        fig.update_yaxes(title_text="Cents per bushel", row=r, col=1)
    fig.update_layout(**{**LAYOUT, **({"height": 720} if rows == 2 else {})})
    return fig, pd.concat(out)


FEED_COLORS = {"Soybean oil": COLOR["SOYBEANS"], "Corn oil": COLOR["CORN"], "Canola oil": ROSE, "Tallow": VIOLET,
               "Yellow grease (incl. used cooking oil)": RUST}  # oils from a crop wear that crop's color


def chart_feedstocks(ctx):
    d = ctx["feed"]
    if d is None:
        return None
    d = d.assign(date=pd.to_datetime(d.period))
    # EIA's monthly series carry a few stray 2019 months, then nothing until 2021.
    # Start the chart where the unbroken monthly run begins, so no line spans the gap.
    months = pd.Series(sorted(d.date.unique()))
    gaps = months[months.diff() > pd.Timedelta(days=45)]
    if len(gaps):
        d = d[d.date >= gaps.iloc[-1]]
    fig = go.Figure()
    for name, color in FEED_COLORS.items():
        s = d[d.feedstock == name].sort_values("date")
        fig.add_scatter(x=s.date, y=s.million_lb, name=name, line=dict(color=color, width=2.5 if name == "Soybean oil" else 1.8),
                        hovertemplate=f"{name} %{{x|%b %Y}}: %{{y:,.0f}} million lb<extra></extra>")
    fig.update_layout(**LAYOUT, yaxis_title="Million pounds per month")
    return fig, d[d.feedstock.isin(FEED_COLORS)].drop(columns="date")


def _vs_avg(fig, x_cur, y_cur, x_avg, y_avg, cur_name, color, unit, fmt):
    """Current year against the average of the five years before it, styled like the export-pace chart."""
    fig.add_scatter(x=x_avg, y=y_avg, name="Prior 5-yr avg", line=dict(color=GRAY, width=2),
                    hovertemplate=f"Prior 5-yr avg %{{x}}: %{{y:{fmt}}} {unit}<extra></extra>")
    fig.add_scatter(x=x_cur, y=y_cur, name=cur_name, line=dict(color=color, width=2.5),
                    hovertemplate=f"{cur_name} %{{x}}: %{{y:{fmt}}} {unit}<extra></extra>")


def chart_ethanol(ctx):
    e = ctx["eth"]
    if e is None:
        return None
    e = e.assign(date=pd.to_datetime(e.week_ending))
    e["marketYear"] = e.date.dt.year - (e.date.dt.month < 9)  # corn marketing year, Sep 1 to Aug 31
    e["week"] = week_of_my(e.date, e.marketYear)
    e = e[e.week <= 52]
    cur = e.marketYear.max()
    avg = e[e.marketYear.between(cur - 5, cur - 1)].groupby("week", as_index=False).thousand_bbl_per_day.mean()
    c = e[e.marketYear == cur].sort_values("week")
    fig = go.Figure()
    _vs_avg(fig, c.week, c.thousand_bbl_per_day, avg.week, avg.thousand_bbl_per_day, my_label(cur),
            COLOR["CORN"], "thousand bbl/day", ",.0f")
    fig.update_layout(**LAYOUT, yaxis_title="Fuel ethanol production, thousand barrels per day",
                      xaxis_title="Week of corn marketing year (Sep 1 = week 1)")
    return fig, e.drop(columns="date")


def chart_crush(ctx):
    c = ctx["crush"]
    if c is None:
        return None
    m = c.assign(mi=c.month.map({k: i + 1 for i, k in enumerate(MONTHS)})).dropna(subset=["mi"])
    m["mi"] = m.mi.astype(int)
    m["my"] = m.year.astype(int) - (m.mi < 9)
    m["pos"] = (m.mi - 9) % 12  # Sep = 0
    m["million_bu"] = m.tons * 2000 / 60 / 1e6  # short tons of 60-lb bushels
    cur = m.my.max()
    xt = [MONTHS[(8 + i) % 12].title() for i in range(12)]
    avg = m[m.my.between(cur - 5, cur - 1)].groupby("pos", as_index=False).million_bu.mean()
    s = m[m.my == cur].sort_values("pos")
    fig = go.Figure()
    _vs_avg(fig, [xt[p] for p in s.pos], s.million_bu, [xt[p] for p in avg.pos], avg.million_bu, my_label(cur),
            COLOR["SOYBEANS"], "million bu", ".0f")
    fig.update_layout(**LAYOUT, yaxis_title="Soybeans crushed, million bushels per month",
                      xaxis=dict(title="Month of marketing year", categoryorder="array", categoryarray=xt))
    return fig, m[["my", "year", "month", "tons", "million_bu"]].rename(columns={"my": "marketYear"})


LONG_YEARS = 20  # the long-run views beside the five-year comparisons


def chart_feedstocks_long(ctx):
    """Vegetable oils used for biofuel by marketing year (ERS Oil Crops Yearbook). Animal fats and used
    cooking oil enter only EIA's monthly survey, which starts in 2021."""
    o = ctx.get("oil")
    if o is None or o.empty:
        return None
    o = o[(o.Attribute_Desc == "Domestic use, Biofuel") & (o.Timeperiod_Desc == "MY Total")
          & o.Commodity_Desc.isin(["Soybean oil", "Canola oil", "Corn oil"])].copy()
    o["value"] = pd.to_numeric(o.Amount, errors="coerce") * o.Unit_Desc.str.startswith("Thousand").map({True: 1e-3, False: 1.0})
    o["my"] = o.Marketing_Year.str[:4].astype(int)
    o = o.dropna(subset=["value"]).drop_duplicates(["Commodity_Desc", "my"], keep="last")
    o = o[o.my > o.my.max() - LONG_YEARS]
    if o.empty:
        return None
    fig = go.Figure()
    for name in ("Soybean oil", "Corn oil", "Canola oil"):
        t = o[o.Commodity_Desc == name].sort_values("my")
        if t.empty:
            continue
        lab = [my_label(y) for y in t.my]
        fig.add_scatter(x=t.my, y=t.value, name=name, mode="lines+markers", customdata=lab,
                        line=dict(color=FEED_COLORS[name], width=2.5 if name == "Soybean oil" else 1.8), marker=dict(size=6),
                        hovertemplate=f"{name} %{{customdata}}: %{{y:,.0f}} million lb<extra></extra>")
        fig.add_scatter(x=t.my.iloc[-1:], y=t.value.iloc[-1:], mode="markers", showlegend=False, hoverinfo="skip",
                        marker=dict(**DIAMOND, color=FEED_COLORS[name]))
    fig.update_layout(**LAYOUT, yaxis_title="Million pounds per marketing year",
                      xaxis_title="Marketing year starting (soybean oil: October; canola oil: June; corn oil: October)")
    out = o[["Commodity_Desc", "Marketing_Year", "value"]].rename(
        columns={"Commodity_Desc": "oil", "Marketing_Year": "marketing_year", "value": "million_lb_biofuel"})
    return fig, out


def chart_ethanol_long(ctx):
    e = ctx.get("eth")
    if e is None or e.empty:
        return None
    e = e.assign(date=pd.to_datetime(e.week_ending)).sort_values("date")
    start = e.date.max() - pd.DateOffset(years=LONG_YEARS)
    fig = go.Figure()
    out = [e[e.date >= start].assign(frequency="weekly")[["date", "thousand_bbl_per_day", "frequency"]]]
    m = ctx.get("ethm")
    if m is not None and not m.empty:
        m = m.assign(date=pd.to_datetime(m.period)).sort_values("date")
        m = m[(m.date >= start) & (m.date < e.date.min())]
        if not m.empty:
            fig.add_scatter(x=m.date, y=m.thousand_bbl_per_day, name="Monthly (before weekly data)",
                            line=dict(color=COLOR["CORN"], width=1.8, dash="dot"),
                            hovertemplate="%{x|%b %Y} monthly: %{y:,.0f} thousand bbl/day<extra></extra>")
            out.insert(0, m.assign(frequency="monthly")[["date", "thousand_bbl_per_day", "frequency"]])
    w = e[e.date >= start]
    fig.add_scatter(x=w.date, y=w.thousand_bbl_per_day, name="Weekly", line=dict(color=COLOR["CORN"], width=1.5),
                    hovertemplate="Week ending %{x|%b %d, %Y}: %{y:,.0f} thousand bbl/day<extra></extra>")
    fig.update_layout(**{**LAYOUT, "hovermode": "closest"},
                      yaxis_title="Fuel ethanol production, thousand barrels per day")
    d = pd.concat(out)
    return fig, d.assign(date=d.date.dt.date)


def chart_crush_long(ctx):
    c = ctx.get("crush")
    if c is None or c.empty:
        return None
    m = c.assign(mi=c.month.map({k: i + 1 for i, k in enumerate(MONTHS)})).dropna(subset=["mi"])
    m["date"] = pd.to_datetime(dict(year=m.year.astype(int), month=m.mi.astype(int), day=1))
    m["million_bu"] = m.tons * 2000 / 60 / 1e6
    m = m.sort_values("date")[["date", "million_bu"]].assign(source="NASS monthly")
    first = m.date.min()
    # Before NASS's monthly series (May 2015) the ERS Oil Crops Yearbook has crush by quarter of the
    # marketing year through 2010/11 (the Census Bureau's survey ended in 2011) and by marketing year
    # throughout. Each quarter is shown as its monthly average, and the gap years as the annual total / 12.
    q, o = None, ctx.get("oil")
    if o is not None and not o.empty:
        PERIODS = {"Sep.–Nov.": (9, 3), "Dec.–Feb.": (12, 3), "Mar.–May": (3, 3), "June–Aug.": (6, 3), "MY Total": (9, 12)}
        t = o[o.Commodity_Desc.eq("Soybeans") & o.Attribute_Desc.eq("Crush") & o.Timeperiod_Desc.isin(PERIODS)
              & (((o.Table_number == 6) & o.Unit_Desc.eq("Thousand bushels") & o.Timeperiod_Desc.ne("MY Total"))
                 | ((o.Table_number == 3) & o.Unit_Desc.eq("Million bushels") & o.Timeperiod_Desc.eq("MY Total")))].copy()
        t["Amount"] = pd.to_numeric(t.Amount, errors="coerce")
        rows = []
        for _, r in t.dropna(subset=["Amount"]).iterrows():
            y0 = int(r.Marketing_Year[:4])
            mo, n = PERIODS[r.Timeperiod_Desc]
            mbu = r.Amount / (1000 if r.Unit_Desc.startswith("Thousand") else 1)
            for k in range(n):
                rows.append(dict(date=pd.Timestamp(year=y0 if mo >= 9 else y0 + 1, month=mo, day=1) + pd.DateOffset(months=k),
                                 million_bu=mbu / n, source="ERS quarterly" if n == 3 else "ERS annual"))
        if rows:
            q = pd.DataFrame(rows).sort_values(["date", "source"], ascending=[True, False])  # quarterly before annual
            q = q.drop_duplicates("date")
            q = q[q.date < first]
    start = m.date.max() - pd.DateOffset(years=LONG_YEARS)
    fig = go.Figure()
    if q is not None and not q[q.date >= start].empty:
        q = q[q.date >= start]
        fig.add_scatter(x=q.date, y=q.million_bu, name="Before monthly data: quarterly or annual crush, shown per month",
                        line=dict(color=COLOR["SOYBEANS"], width=1.8, dash="dot", shape="hv"), customdata=q.source,
                        hovertemplate="%{x|%b %Y}, %{customdata} ÷ months: %{y:.0f} million bu<extra></extra>")
    else:
        q = None
    fig.add_scatter(x=m.date, y=m.million_bu, name="Monthly", mode="lines", line=dict(color=COLOR["SOYBEANS"], width=2),
                    hovertemplate="%{x|%b %Y}: %{y:.0f} million bu<extra></extra>")
    fig.update_layout(**{**LAYOUT, "hovermode": "closest"}, yaxis_title="Soybeans crushed, million bushels per month")
    d = pd.concat([x for x in (q, m) if x is not None])
    return fig, d.assign(date=d.date.dt.date)


def chart_sa_china(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    lines = [("Brazil production", "Production", "BR", COUNTRY["BR"], "solid"),
             ("Brazil exports", "Exports", "BR", COUNTRY["BR"], "dot"),
             ("Argentina production", "Production", "AR", COUNTRY["AR"], "solid"),
             ("U.S. exports", "Exports", "US", COUNTRY["US"], "dot"),
             ("China imports", "Imports", "CH", INK, "solid")]
    fig, rows = go.Figure(), {}
    for name, attr, cc, color, dash in lines:
        s = (psd_attr(psd, "SOYBEANS", attr, cc) / 1000).loc[2000:]
        rows[name] = s
        fig.add_scatter(x=s.index, y=s.values, name=name, line=dict(color=color, width=2.5 if cc == "CH" else 2, dash=dash),
                        hovertemplate=f"{name} %{{x}}: %{{y:.1f}} mmt<extra></extra>")
    fig.update_layout(**LAYOUT, yaxis_title="Million metric tons", xaxis_title="Marketing year (PSD local year)")
    return fig, pd.DataFrame(rows).reset_index(names="marketYear")


CHINA_COMMITMENT_MMT = 25  # U.S.-China arrangement: 25 mmt of U.S. soybeans a year, calendar 2026-2028


def chart_china_soy(ctx):
    esr = ctx["esr"]
    if esr is None:
        return None
    e = esr[(esr.crop == "SOYBEANS") & esr.country.astype(str).str.upper().str.startswith("CHINA")]
    fig = make_subplots(rows=1, cols=2, horizontal_spacing=0.1,
                        subplot_titles=("Marketing year: commitments by week", "Calendar year: net new sales against the commitment"))
    # Left: marketing-year commitments (shipped + outstanding), current year against the four before.
    wk = e.groupby(["marketYear", "weekEndingDate"], as_index=False)[["accumulatedExports", "outstandingSales"]].sum()
    wk["commit_mmt"] = (wk.accumulatedExports + wk.outstandingSales) / 1e6
    wk["week"] = week_of_my(wk.weekEndingDate, wk.marketYear)
    cur = wk.marketYear.max()
    for my in range(cur - 4, cur + 1):
        d = wk[wk.marketYear == my].sort_values("week")
        if d.empty:
            continue
        is_cur = my == cur
        fig.add_scatter(x=d.week, y=d.commit_mmt, showlegend=False,
                        line=dict(color=COLOR["SOYBEANS"] if is_cur else GRAY, width=2.5 if is_cur else 1.2),
                        hovertemplate=f"{my_label(my)} week %{{x}}: %{{y:.1f}} mmt<extra></extra>", row=1, col=1)
        fig.add_annotation(x=d.week.iloc[-1], y=d.commit_mmt.iloc[-1], text=my_label(my), showarrow=False,
                           xanchor="left", xshift=4, font=dict(size=11, color=INK if is_cur else INK2),
                           row=1, col=1)
    # Right: weekly net sales for the current and next marketing year, summed by calendar year. A week
    # reported under two ESR marketing years is taken from the earlier one, which already holds next-year sales.
    n = e.sort_values("esrMarketYear").drop_duplicates(["weekEndingDate", "countryCode"], keep="first")
    n = n.assign(date=pd.to_datetime(n.weekEndingDate),
                 net=(n.currentMYNetSales.fillna(0) + n.nextMYNetSales.fillna(0)) / 1e6)
    n = n.groupby("date", as_index=False)["net"].sum().sort_values("date")
    n["year"] = n.date.dt.year
    n["cum_mmt"] = n.groupby("year")["net"].cumsum()
    n["doy"] = n.date.dt.dayofyear
    cy = n.year.max()
    for y in range(cy - 2, cy + 1):
        d = n[n.year == y]
        if d.empty:
            continue
        is_cur = y == cy
        fig.add_scatter(x=d.date.dt.strftime("2000-%m-%d"), y=d.cum_mmt, showlegend=False,
                        line=dict(color=COLOR["SOYBEANS"] if is_cur else GRAY, width=2.5 if is_cur else 1.2),
                        hovertemplate=f"{y}, week ending %{{customdata}}: %{{y:.1f}} mmt<extra></extra>",
                        customdata=d.date.dt.strftime("%b %d"), row=1, col=2)
        fig.add_annotation(x=d.date.dt.strftime("2000-%m-%d").iloc[-1], y=d.cum_mmt.iloc[-1], text=str(y),
                           showarrow=False, xanchor="left", xshift=4,
                           font=dict(size=11, color=INK if is_cur else INK2), row=1, col=2)
    fig.add_hline(y=CHINA_COMMITMENT_MMT, line=dict(color=GRAY, width=1.2, dash="dash"),
                  annotation_text=f"Commitment: {CHINA_COMMITMENT_MMT} mmt a year, 2026–2028",
                  annotation_position="top left", row=1, col=2)
    fig.update_layout(**{**LAYOUT, "height": 460, "margin": dict(l=60, r=50, t=50, b=50)})
    fig.update_yaxes(title_text="Million metric tons", row=1, col=1)
    fig.update_xaxes(title_text="Week of marketing year (Sep 1 = week 1)", row=1, col=1)
    fig.update_xaxes(title_text="Week ending", tickformat="%b", dtick="M2", row=1, col=2)
    data = pd.concat([wk.assign(view="marketing year commitments"),
                      n.drop(columns="doy").assign(view="calendar-year net sales")])
    return fig, data


def chart_farm_income(ctx):
    f = ctx["fiw"]
    if f is None:
        return None
    colors = {"Net farm income": VIOLET, "Net cash farm income": TEAL, "Government payments": RUST}
    fig, rows = go.Figure(), []
    for v, color in colors.items():
        s = f[(f.variable == v) & (f.year >= 2000)].set_index("year")["thousand_usd"].sort_index() / 1e6
        if s.empty:
            continue
        fig.add_scatter(x=s.index, y=s.values, name=v, line=dict(color=color, width=2),
                        hovertemplate=f"{v} %{{x}}: $%{{y:.1f}} billion<extra></extra>")
        rows.append(s.rename("billion_usd").reset_index().assign(variable=v))
    last = int(f.year.max())
    fig.add_vrect(x0=last - 0.5, x1=last + 0.5, fillcolor="#f4f4f4", line_width=0,
                  annotation_text="Forecast", annotation_position="top left")
    fig.update_layout(**LAYOUT, yaxis_title="Billion dollars, nominal")
    return fig, pd.concat(rows)


def chart_land(ctx):
    land = ctx["land"]
    if land is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Cropland value", "Cropland cash rent"), horizontal_spacing=0.1)
    for j, series in enumerate(("Cropland value", "Cropland cash rent"), start=1):
        for geo, color in (("Indiana", ACCENT), ("United States", GRAY)):
            s = land[(land.series == series) & (land.geography == geo)].sort_values("year")
            fig.add_scatter(x=s.year, y=s.usd_per_acre, name=geo, line=dict(color=color, width=2),
                            legendgroup=geo, showlegend=j == 1, row=1, col=j)
    fig.update_layout(**{**LAYOUT, "height": 420})
    fig.update_yaxes(title_text="$ per acre, nominal", row=1, col=1)
    return fig, land


def chart_prime(ctx):
    r = ctx["prime"]
    if r is None:
        return None
    r = r.assign(date=pd.to_datetime(r.date))
    r = r[r.date >= "2000-01-01"]
    fig = go.Figure()
    fig.add_scatter(x=r.date, y=r.prime_rate_pct, line=dict(color=ACCENT, width=2), showlegend=False,
                    hovertemplate="%{x|%b %Y}: %{y:.2f}%<extra></extra>")
    fig.update_layout(**LAYOUT, yaxis_title="Bank prime loan rate, percent")
    return fig, r.drop(columns="date")


def chart_paid_received(ctx):
    ix = ctx["idx"]
    if ix is None:
        return None
    fig = go.Figure()
    for name, color in (("Prices received", VIOLET), ("Prices paid", TEAL)):
        s = ix[(ix["index"] == name) & (ix.year >= 1990)].sort_values("year")
        fig.add_scatter(x=s.year, y=s.value, name=name + (" (all farm commodities)" if "received" in name else
                                                       " (commodities, services, interest, taxes and wages)"),
                        line=dict(color=color, width=2))
    fig.add_hline(y=100, line=dict(color=LIGHT, width=1))
    fig.update_layout(**LAYOUT, yaxis_title="Index, 2011 = 100")
    return fig, ix



CHARTS = [
    dict(id="us-production-price", fn=chart_us_production_price, sources=["nass"],
         inputs=["nass_us_production", "nass_us_mya_price"],
         title="U.S. corn and soybean production and marketing-year average price",
         text="Annual U.S. production (top) and the season-average price received by farmers (bottom). "
              "Production and price are plotted on separate panels so neither scale distorts the other. "
              "Prices are nominal. The current marketing year's price appears only after NASS publishes it; "
              "until then, see USDA's WASDE projection.",
         series="NASS short_desc: 'CORN, GRAIN - PRODUCTION, MEASURED IN BU'; 'SOYBEANS - PRODUCTION, MEASURED IN BU'; "
                "'... - PRICE RECEIVED, MEASURED IN $ / BU' (reference period MARKETING YEAR).",
         cadence="Production: Crop Production reports (noon ET). Prices: Agricultural Prices (3 PM ET, end of month)."),
    dict(id="brazil-production", fn=chart_brazil, sources=["psd"], inputs=["psd_country_balance"],
         title="Brazil corn and soybean production and harvested area",
         text="USDA's estimates of Brazil's corn and soybean crops by marketing year: production in million metric "
              "tons (top) and harvested area in million acres (bottom), converted from USDA's hectares at 2.471 acres "
              "per hectare. "
              "Brazil's corn total includes the second-crop (safrinha) corn planted after soybeans. "
              "The diamonds are USDA's current projection for the newest marketing year, the crop Brazil harvests "
              "early in the next calendar year. "
              "Conab, Brazil's national supply company, publishes its own monthly estimates, which can differ from USDA's.",
         series="PSD commodity 0440000 (corn), 2222000 (soybeans); country BR; attributes Production and Area "
                "Harvested (thousand hectares).",
         cadence="Monthly with WASDE (noon ET)."),
    dict(id="top-exporters", fn=chart_exporters, sources=["psd"], inputs=["psd_country_balance"],
         title="Exports by the five largest exporters",
         text="Exports by the five largest exporters in the latest marketing year, stacked, with all other "
              "countries combined. Brazil has displaced the United States as the largest soybean exporter and now "
              "rivals it in corn.",
         series="PSD attribute Exports, all countries; top five ranked on the latest marketing year.",
         cadence="Monthly with WASDE (noon ET)."),
    dict(id="export-pace", fn=chart_export_pace, sources=["esr", "psd"],
         inputs=["esr_weekly_by_country", "psd_country_balance"],
         title="U.S. export commitments and shipments as a share of USDA's export estimate",
         text="Cumulative export commitments (shipments plus outstanding sales) and cumulative shipments, each as a "
              "percentage of USDA's current export estimate for the marketing year. The gray lines show the average "
              "of the five previous marketing years at the same week. A current line above the average means sales "
              "are running ahead of the pace needed to reach USDA's number.",
         series="ESR commodity 401 (corn), 801 (soybeans): accumulatedExports + outstandingSales, all destinations; "
                "denominator: PSD U.S. Exports for the same marketing year.",
         cadence="Weekly, Thursdays 8:30 AM ET; denominator updates with WASDE."),
    dict(id="china-soybeans", fn=chart_china_soy, sources=["esr"], inputs=["esr_weekly_by_country"],
         title="U.S. soybean sales to China",
         text="Left: cumulative soybean commitments (shipments plus outstanding sales) to China by week of the "
              "marketing year, current year against the four before it. Right: weekly net new sales to China for "
              "the current and next marketing years, summed over each calendar year, against China's commitment to "
              "buy 25 million metric tons of U.S. soybeans a year in 2026 to 2028. Net sales count cancellations, "
              "and sales booked to unknown destinations that later go to China are not counted until reassigned. "
              "Export Sales were not published for several weeks in fall 2025, so that stretch is missing.",
         series="ESR commodity 801, destination China: accumulatedExports + outstandingSales (left); "
                "currentMYNetSales + nextMYNetSales summed by calendar year (right).",
         cadence="Weekly, Thursdays 8:30 AM ET."),
    dict(id="use-shares", fn=chart_use_shares, sources=["psd"], inputs=["psd_country_balance"],
         title="Exports and main domestic use as a share of total U.S. use",
         text="For corn: exports and food, seed and industrial use (mostly ethanol) as a percentage of total use. "
              "For soybeans: exports and crush. Total use is domestic consumption plus exports. The latest year is "
              "USDA's projection.",
         series="PSD U.S. attributes Exports, Domestic Consumption, FSI Consumption (corn), Crush (soybeans).",
         cadence="Monthly with WASDE (noon ET)."),
    dict(id="stocks-to-use", fn=chart_stocks_to_use, sources=["psd"], inputs=["psd_country_balance"],
         title="Ending stocks as a percentage of use: world, world excluding China, and United States",
         text="China holds a large share of world corn stocks that rarely reach the export market, so the world "
              "ratio overstates the supply buffer available to importers. The ex-China and U.S. lines are the more "
              "useful guides to price.",
         series="PSD Ending Stocks / Domestic Consumption (world, world ex-China); U.S. uses Domestic Consumption + Exports.",
         cadence="Monthly with WASDE (noon ET)."),
    dict(id="stocks-price", fn=chart_stu_price, sources=["psd", "nass", "wasde"],
         inputs=["psd_country_balance", "nass_us_mya_price", "wasde_us_balance"],
         title="U.S. stocks-to-use and the season-average price",
         text="Each round point is a finished marketing year since 2006/07, labeled by its starting year, with "
              "NASS's season-average price. The large outlined diamond is the current marketing year as the latest "
              "WASDE projects it: projected ending stocks over projected total use, and USDA's projected "
              "season-average farm price. It moves with every WASDE and is left out of the fits, which use finished "
              "years only. When NASS publishes the final price for that year, it joins the round points and the "
              "diamond moves to the next marketing year. "
              "The gray curves are re-estimated every time the data update. Both use price = a × STU^b with b "
              "negative, fit in logs, so price rises without bound as stocks-to-use goes to zero and falls toward "
              "zero, never below it, as stocks grow. Out of sample it predicts about as well as the best of a + b/STU, "
              "ln(price) = a + b/STU, a + b ln STU, a straight line and three-parameter forms (leave-one-out error "
              "within 2 cents a bushel). The soybean fit is loose: "
              "stocks-to-use explains roughly a third of the variation in the soybean price, against about two "
              "thirds for corn, because export demand from China and soybean oil demand for biofuel move the "
              "soybean price at a given level of stocks. Prices are nominal, so the early years "
              "sit low partly because the general price level was lower.",
         series="PSD U.S. Ending Stocks / (Domestic Consumption + Exports) and NASS marketing-year average price for "
                "finished years; for the current year, WASDE projected Ending Stocks / Use, Total and Avg. Farm Price.",
         cadence="Monthly with WASDE (noon ET); final prices when NASS publishes them."),
    dict(id="balance-sheet", fn=chart_wasde_tables, sources=["wasde"], inputs=["wasde_us_balance"],
         title="U.S. corn and soybean balance sheets: the latest WASDE",
         text="USDA's U.S. corn and soybean supply and use tables as published in the latest WASDE: area, yield, "
              "supply, each use category, ending stocks and the season-average farm price, in WASDE's own units, "
              "for the last two marketing years and the current projection, with the change from the prior "
              "month's report. Stocks-to-use is computed here from the table.",
         series="WASDE report data, tables \"U.S. Feed Grains and Corn Supply and Use\" (corn rows) and "
                "\"U.S. Soybeans and Products Supply and Use (Domestic Measure)\" (soybean rows).",
         cadence="Monthly WASDE at noon ET (next: January 12, 2027). USDA posts the report data file the "
                 "following day, and the table updates on the next scheduled run."),
    dict(id="use-components", fn=chart_use_components, sources=["ers_feed", "psd"],
         inputs=["ers_feed_grains", "psd_country_balance"],
         title="Where U.S. corn and soybeans go: ethanol, feed, crush and exports",
         text="Corn use split into fuel ethanol, feed and residual, other food, seed and industrial use, and exports, "
              "from ERS's Feed Grains Database. Soybean use split into crush, exports, and seed, feed and residual, "
              "from PSD. Million bushels by marketing year; the latest year is USDA's projection.",
         series="ERS Feed Grains Yearbook Table 4 and Table 31 (corn, million bushels); PSD U.S. Crush, "
                "Domestic Consumption and Exports (soybeans, converted at 36.744 bu/t).",
         cadence="ERS Feed Grains: monthly, 1 to 2 business days after WASDE. PSD: with WASDE."),
    dict(id="returns", fn=chart_returns, sources=["ers_car"], inputs=["ers_costs_returns"],
         title="Returns per acre: corn and soybeans, U.S. average",
         text="Value of production minus operating costs (seed, fertilizer, chemicals, fuel, repairs, custom work, "
              "interest) and minus total costs, which add hired and unpaid labor, machinery capital recovery, land "
              "at its rental rate, taxes, insurance and overhead. U.S. averages from ERS's farm surveys, dollars "
              "per planted acre, nominal. The gap between the crops is what drives next spring's acreage split.",
         series="ERS Commodity Costs and Returns, Region 'U.S. total': 'Value of production less operating costs', "
                "'Value of production less total costs listed'.",
         cadence="Annual, in the fall for the prior crop year (next scheduled update May 3, 2027)."),
    dict(id="breakeven", fn=chart_breakeven, sources=["ers_car"], inputs=["ers_costs_returns", "ers_cost_forecasts"],
         title="Break-even prices: cost per bushel against the harvest price",
         text="Total and operating costs per planted acre divided by yield per planted acre, against the harvest-time "
              "price ERS uses to value the crop. Where the price line sits below the total-cost line, the average "
              "farm did not cover its full costs, land included. Dotted lines extend costs with ERS's forecasts for "
              "the current and next year, divided by the average yield of the last five survey years, since ERS "
              "forecasts no yield; actual break-evens will move with the crop.",
         series="ERS Commodity Costs and Returns, U.S. total: Total, costs listed; Total, operating costs; Yield; "
                "Price. ERS Cost-of-Production Forecasts, U.S. total.",
         cadence="History: annual (next May 3, 2027). Forecasts: next June 17, 2027."),
    dict(id="input-costs", fn=chart_cost_components, sources=["ers_car"], inputs=["ers_costs_returns", "ers_cost_forecasts"],
         title="Input costs per acre: fertilizer, seed and chemicals",
         text="The largest operating costs per planted acre, U.S. average, with ERS's forecasts for the current and "
              "next year dotted. Fertilizer is corn's biggest cash cost and the main reason corn's cost per acre "
              "runs well above soybeans'.",
         series="ERS Commodity Costs and Returns and Cost-of-Production Forecasts, U.S. total: Fertilizer, Seed, "
                "Chemicals, Total operating costs.",
         cadence="History: annual (next May 3, 2027). Forecasts: next June 17, 2027."),
    dict(id="fertilizer", fn=chart_fertilizer, sources=["mmn"], inputs=["mmn_illinois_production_cost"],
         title="Fertilizer prices, Illinois retail",
         text="Average retail prices that Illinois dealers quote for the main nitrogen, phosphate and potash "
              "products, in dollars per ton, from USDA Market News' bi-weekly survey.",
         series="AMS Market News report 3195, Illinois Production Cost Report: average price by product.",
         cadence="Every other Thursday."),
    dict(id="world-fertilizer", fn=chart_world_fertilizer, sources=["worldbank"], inputs=["worldbank_fertilizer"],
         title="World fertilizer prices since 2019",
         text="Monthly world prices for urea, DAP, TSP and potash from the World Bank's Pink Sheet, in U.S. dollars "
              "per metric ton. These are export prices at major ports, not Illinois retail, but they cover the 2021-22 "
              "run-up that the Illinois retail series above cannot: AMS's API holds prices for that report only from "
              "April 2024.",
         series="World Bank Commodity Price Data (Pink Sheet), monthly averages, nominal US$/mt.",
         cadence="Monthly, in the first days of the following month."),
    dict(id="indiana-cash", fn=chart_indiana_cash, sources=["mmn"], inputs=["mmn_indiana_grain_bids"],
         title="Indiana cash corn and soybean prices, last 252 report days (about one year)",
         text="The average spot cash bid at Indiana country elevators, across the regions in USDA Market News' "
              "Indiana Grain Bids report, in dollars per bushel (nominal), for the last 252 daily reports. These "
              "are the cash prices behind the basis chart below; the basis chart shows how they sit against futures.",
         series="USDA AMS Market News, Indiana Grain Bids (report 3463), spot (current) country-elevator bids, "
                "average of the regional bids each day.",
         cadence="Daily, business days (AMS Market News)."),
    dict(id="diesel", fn=chart_diesel, sources=["eia"], inputs=["eia_weekly_diesel"],
         title="U.S. retail diesel price, weekly, last five years",
         text="The U.S. average retail price of on-highway No. 2 diesel, taxes included, in dollars per gallon, "
              "as EIA surveys it each Monday. It is the price closest to what farms pay for fieldwork, drying "
              "and hauling; farm off-road diesel is untaxed, so it runs below this by the federal and state road "
              "taxes. The diamond is the latest week.",
         series="EIA Gasoline and Diesel Fuel Update, U.S. No. 2 diesel retail price (EMD_EPD2D_PTE_NUS_DPG), weekly.",
         cadence="Weekly, Monday afternoon (Tuesday after a Monday holiday)."),
    dict(id="price-ratio", fn=chart_price_ratio, sources=["nass"], inputs=["nass_us_monthly_price"],
         title="Soybean to corn price ratio",
         text="The U.S. average price farmers received for soybeans divided by the price for corn, monthly. A high "
              "ratio favors soybean acres and a low one favors corn; planting decisions turn on the new-crop "
              "futures ratio in winter, which this cash-price ratio tracks loosely. The dashed line is the average "
              "since 2000.",
         series="NASS monthly price received, soybeans and corn, $/bu.",
         cadence="Monthly, Agricultural Prices (3 PM ET, end of month)."),
    dict(id="planted-acres", fn=chart_planted_acres, sources=["nass"], inputs=["nass_us_planted_acres"],
         title="U.S. corn and soybean planted acres, last 20 years",
         text="Planted acres from NASS, corn for all purposes and soybeans, for the last 20 years with final "
              "estimates. The open diamonds are next year's forecast from the acreage forecast table below "
              "until NASS publishes Prospective Plantings.",
         series="NASS Quick Stats, planted acres, U.S. total, annual.",
         cadence="Prospective Plantings (March 31), Acreage (June 30) and Crop Production."),
    dict(id="acres-mya", fn=chart_acres_mya, sources=["nass", "wasde"],
         inputs=["nass_us_planted_acres", "nass_us_mya_price", "wasde_us_balance"],
         title="Soybean to corn planted acres against last season's price ratio",
         text="Each point is a planting year since 2000: soybean planted acres divided by corn planted acres "
              "(vertical), against the ratio of the two crops' season-average prices received in the marketing "
              "year that ended as farmers planted (horizontal). The orange diamond is the latest year. The open blue "
              "diamond is next spring's planting year: USDA's current WASDE price projection for the marketing "
              "year now under way, against NASS acres once published and, before that, the acreage-system "
              "forecast below. The dashed line is a least-squares fit.",
         series="NASS planted acres (corn for all purposes, soybeans); NASS marketing-year average price received; "
                "WASDE projected season-average farm price.",
         cadence="Planted acres: Acreage (June 30) and Crop Production; final in January. Prices: Agricultural "
                 "Prices (end of month)."),
    dict(id="acres-futures", fn=chart_acres_futures, sources=["nass", "barchart"],
         inputs=["nass_us_planted_acres", "barchart_newcrop_futures"],
         title="Soybean to corn planted acres against the winter new-crop futures ratio",
         text="Each point is a planting year since 2000: soybean planted acres divided by corn planted acres "
              "(vertical), against November soybean futures divided by December corn futures for that year, "
              "averaged over daily closes from January 1 to March 1 (horizontal), the weeks when most acreage "
              "decisions are made. The orange diamond is the latest year. The open blue diamond is the next planting "
              "year: its contracts' average so far once January starts, or their latest close before then, "
              "against NASS acres once published and, before that, the acreage-system forecast below.",
         series="Barchart getHistory, CBOT November soybeans (ZSX) and December corn (ZCZ), daily close; NASS "
                "planted acres.",
         cadence="Futures: every scheduled run. Planted acres: Acreage (June 30) and Crop Production."),
    dict(id="acreage-model", fn=chart_acreage_model, sources=["nass", "barchart", "ers_car", "baseline", "wasde"],
         inputs=["nass_us_planted_acres", "nass_acreage_detail", "barchart_newcrop_futures",
                 "ers_costs_returns", "ers_cost_forecasts", "ers_wheat_costs", "usda_baseline_planted",
                 "wasde_us_balance"],
         title="Acreage forecast: corn, soybeans and wheat",
         text="Six ways of forecasting planted acres, each scored by how well it would have forecast past "
              "years. Every model uses the previous year's acres. M1 is the original system: acres in levels on "
              "January to March futures and the soybean/corn and wheat/corn price ratios. M2 takes logs, so "
              "coefficients are elasticities and the ratios drop out (a log ratio is the difference of two log "
              "prices already in the equation); prices are February averages, the window crop insurance uses "
              "to set projected prices. M3 replaces prices with expected net returns per acre: February futures "
              "times trend yield minus ERS operating costs, which brings fertilizer and other input costs in. "
              "M4 splits wheat: winter wheat is sown the fall before, so it is taken as given once NASS reports "
              "winter wheat seedings in January, and before that comes from its own equation on July wheat "
              "futures in late August and early September; corn, soybean and spring and durum wheat equations "
              "use February prices and that winter wheat area. M5 is M4 estimated by ridge regression, which "
              "shrinks the coefficients toward zero to cut the noise from correlated prices with about 25 "
              "years of data. M6 forecasts total corn, soybean and wheat acres (log total on its own lag and log "
              "February futures) and each crop's share of that total (logit share on its lagged logit share and "
              "log February futures, with wheat also on winter wheat sown as in M4), rescaling the shares to "
              "sum to one; every equation has a 2019 dummy for the wet spring, set to zero for the forecast. "
              "M6 is the highlighted row and supplies the forecast shown on the acreage charts above. The "
              "ensemble is an equal-weight average of all six models' forecasts. The table moves to the next planting year once NASS publishes "
              "acres.",
         series="NASS planted acres (corn for all purposes, soybeans, all wheat, winter wheat, other spring "
                "wheat, durum), winter wheat seedings, Prospective Plantings and yields; Barchart getHistory, "
                "CBOT December corn (ZCZ), November soybeans (ZSX) and July wheat (ZWN), daily close; ERS "
                "operating costs per planted acre, history and forecasts.",
         cadence="Re-estimated every scheduled run. Futures: every run. Winter wheat seedings: mid-January. "
                 "Planted acres: Prospective Plantings (March 31), Acreage (June 30) and Crop Production."),
    dict(id="acreage-coefs", fn=chart_acreage_coefs, sources=["nass", "barchart", "ers_car"],
         inputs=["nass_us_planted_acres", "nass_acreage_detail", "barchart_newcrop_futures",
                 "ers_costs_returns", "ers_cost_forecasts", "ers_wheat_costs"],
         title="Acreage model coefficients",
         text="Coefficients of the single model with the lowest out-of-sample error in the table above, estimated on every year "
              "available. For M6 the total equation is in logs and the share equations are in logits of the share. The download has every model's coefficients.",
         series="As in the acreage forecast table.",
         cadence="Re-estimated every scheduled run."),
    dict(id="basis", fn=chart_basis, sources=["mmn", "barchart"], inputs=["mmn_indiana_grain_bids", "barchart_july_futures"],
         title="Indiana cash basis: corn and soybeans",
         text="The average spot basis, cash bid minus the futures contract each bid is quoted against, across "
              "the Indiana country-elevator regions in USDA Market News' Indiana Grain Bids report, in cents per "
              "bushel. A weaker (more negative) basis means local buyers are paying less relative to futures. "
              "The report was weekly (Tuesdays) until 2022 and daily since. Around contract rolls, mostly in "
              "summer, some regions quote against the next contract, so the average can jump when the reference "
              "month changes; strong old-crop soybean basis in the summers of 2021 to 2023 was real. The bottom "
              "panel removes those jumps: it measures the same spot cash bids against one contract for the whole "
              "season, the following July (bids from mid-July 2026 through mid-July 2027 against July 2027, and "
              "so on). In late July and August, after the old-crop July contract expires, the bids are measured "
              "against the next year's July. Because July sits above the fall contracts by the carry, "
              "July-based basis looks weaker in the fall and narrows toward July.",
         series="AMS Market News report 3463, Indiana Grain Bids: midpoint of basis Min and basis Max, spot (current) "
                "country-elevator bids, averaged across regions each day. Bottom panel: the average cash bid minus "
                "that day's close of the following CBOT July contract (ZCN, ZSN), from Barchart getHistory.",
         cadence="Daily, business days."),
    dict(id="biofuel-feedstocks", fn=chart_feedstocks, sources=["eia"], inputs=["eia_biofuel_feedstocks"],
         title="Fats and oils used to make biofuels",
         text="Monthly use of soybean oil and the competing fats and oils at U.S. biodiesel and renewable diesel "
              "plants. Soybean oil demand from these plants depends on federal Renewable Fuel Standard volumes, the "
              "45Z clean fuel production credit and state low-carbon fuel programs, which favor lower-carbon "
              "feedstocks such as tallow and used cooking oil.",
         series="EIA series M_EPOOBDSO, M_EPOOBDCNO, M_EPOOBDCO, M_EPOOBDFSTL, M_EPOOBDFSYG (_YIFBP_NUS_MMLB): "
                "feedstocks consumed for biofuel production, million pounds.",
         cadence="Monthly, end of month, for the month two months earlier."),
    dict(id="biofuel-feedstocks-long", fn=chart_feedstocks_long, sources=["ers_oil"], inputs=["ers_oil_crops"],
         title="Vegetable oils used to make biofuels, last 20 marketing years",
         text="Soybean, corn and canola oil used for biofuel each marketing year, from the ERS Oil Crops Yearbook. "
              "The longer view of the monthly chart above. Tallow and used cooking oil are not in the yearbook; EIA "
              "reports them only from 2021, in the monthly chart. The diamonds mark the newest marketing year in the "
              "yearbook, which can still be USDA's projection.",
         series="ERS Oil Crops Yearbook, soybean oil (table 5), canola oil (table 26) and corn oil (table 33): "
                "domestic use, biofuel, million pounds.",
         cadence="Monthly updates to the yearbook; the newest year changes with WASDE."),
    dict(id="ethanol", fn=chart_ethanol, sources=["eia"], inputs=["eia_weekly_ethanol"],
         title="U.S. fuel ethanol production, weekly",
         text="Weekly fuel ethanol output by week of the corn marketing year (September to August), the current "
              "year against the average of the five marketing years before it, as in the export-pace chart. "
              "Ethanol takes roughly a third of U.S. corn use, so the weekly pace is the most current read on corn grind.",
         series="EIA series W_EPOOXE_YOP_NUS_MBBLD: fuel ethanol production, thousand barrels per day.",
         cadence="Weekly, Wednesdays 10:30 AM ET."),
    dict(id="ethanol-long", fn=chart_ethanol_long, sources=["eia"], inputs=["eia_weekly_ethanol", "eia_monthly_ethanol"],
         title="U.S. fuel ethanol production, last 20 years",
         text="Weekly fuel ethanol output over the last 20 years, the longer view of the weekly chart above. EIA's "
              "weekly series starts in June 2010; before that the dotted line is EIA's monthly production, in the same "
              "units.",
         series="EIA series W_EPOOXE_YOP_NUS_MBBLD (weekly, thousand barrels per day) and M_EPOOXE_YOP_NUS_1 "
                "(monthly, thousand barrels, divided by days in the month): fuel ethanol production.",
         cadence="Weekly, Wednesdays 10:30 AM ET."),
    dict(id="crush", fn=chart_crush, sources=["nass"], inputs=["nass_soybean_crush"],
         title="U.S. soybean crush, monthly",
         text="Soybeans crushed each month of the soybean marketing year (September to August), the current year "
              "against the average of the five marketing years before it, as in the export-pace chart. Million "
              "bushels, converted from short tons at 33.33 bushels per ton.",
         series="NASS Fats and Oils: Oilseed Crushings, soybeans crushed (monthly, tons).",
         cadence="Monthly, about the first business day of the month."),
    dict(id="crush-long", fn=chart_crush_long, sources=["nass", "ers_oil"], inputs=["nass_soybean_crush", "ers_oil_crops"],
         title="U.S. soybean crush, last 20 years",
         text="Soybeans crushed each month over the last 20 years, the longer view of the monthly chart above, in "
              "million bushels. NASS's monthly series starts in May 2015. Before that the dotted steps are ERS crush "
              "spread evenly over the months: by quarter through the 2010/11 marketing year, when the Census "
              "Bureau's monthly survey ended, and by marketing year from 2011/12 to 2014/15.",
         series="NASS Fats and Oils: Oilseed Crushings (monthly, tons, converted at 33.33 bushels per ton); ERS Oil "
                "Crops Yearbook, soybean crush by quarter of the marketing year (table 6) and by marketing year (table 3).",
         cadence="Monthly, about the first business day of the month."),
    dict(id="south-america-china", fn=chart_sa_china, sources=["psd"], inputs=["psd_country_balance"],
         title="South American soybean production and China's imports",
         text="Brazil and Argentina's soybean crops and Brazil's exports, against China's imports and U.S. exports. "
              "Brazil's production has grown faster than China's imports, which is why Brazil now supplies most of "
              "China's soybeans and U.S. sales to China depend on trade policy.",
         series="PSD commodity 2222000: Production (BR, AR), Exports (BR, US), Imports (CH).",
         cadence="Monthly with WASDE (noon ET)."),
    dict(id="farm-income", fn=chart_farm_income, sources=["ers_fiw"], inputs=["ers_farm_income"],
         title="U.S. net farm income and government payments",
         text="ERS's estimates of net farm income, net cash farm income and total government payments to farmers for the "
              "whole U.S. farm sector, nominal dollars. The latest year is a forecast.",
         series="ERS Farm Income and Wealth Statistics, U.S.: Net farm income; Net cash income; Value of "
                "government payments, total.",
         cadence="February, September and December (next February 4, 2027)."),
    dict(id="land-values", fn=chart_land, sources=["nass"], inputs=["nass_land_values"],
         title="Cropland values and cash rents: Indiana and United States",
         text="Average cropland value and cash rent per acre from NASS's annual Land Values survey, nominal.",
         series="NASS 'AG LAND, CROPLAND - ASSET VALUE, MEASURED IN $ / ACRE'; 'AG LAND, CROPLAND - RENT, CASH, "
                "MEASURED IN $ / ACRE'; national and Indiana.",
         cadence="Annual, early August."),
    dict(id="interest-rates", fn=chart_prime, sources=["fred"], inputs=["fred_prime_rate"],
         title="Interest rates: bank prime loan rate",
         text="The prime rate that banks quote, monthly average. Most farm operating loans are priced off prime or "
              "a similar benchmark, so it tracks the cost of carrying inventory and financing inputs.",
         series="Federal Reserve H.15, Bank Prime Loan Rate (FRED series MPRIME), monthly.",
         cadence="Monthly."),
    dict(id="paid-received", fn=chart_paid_received, sources=["nass"], inputs=["nass_price_indexes"],
         title="Prices farmers receive against prices they pay",
         text="NASS's annual indexes of prices received for all farm commodities and prices paid for commodities, "
              "services, interest, taxes and farm wage rates (PPITW), both 2011 = 100. When the paid line rises faster than the received "
              "line, farm margins narrow.",
         series="NASS Agricultural Prices: index for price received, commodity totals; index for price paid, PPITW "
                "(commodities, services, interest, taxes and wage rates) (2011 = 100).",
         cadence="Annual series published with Agricultural Prices (3 PM ET, end of month)."),
]

GROUPS = [
    ("Supply, use and price", ["us-production-price", "balance-sheet", "use-components", "use-shares",
                               "stocks-to-use", "stocks-price", "indiana-cash",
                               "planted-acres", "acres-mya", "acres-futures", "acreage-model", "acreage-coefs"]),
    ("Profitability and costs", ["returns", "breakeven", "input-costs", "fertilizer", "world-fertilizer", "diesel", "price-ratio", "basis"]),
    ("Biofuel demand", ["biofuel-feedstocks", "biofuel-feedstocks-long", "ethanol", "ethanol-long", "crush", "crush-long"]),
    ("Trade and competition", ["brazil-production", "top-exporters", "south-america-china", "export-pace",
                               "china-soybeans"]),
    ("Farm finances", ["farm-income", "land-values", "interest-rates", "paid-received"]),
]




# ---------------------------------------------------------------- data freshness

# Datasets where every scheduled release brings a new period (a week, month or report). Only for
# these can the page say a newer release is missing; an annual series does not change each month.
EACH_RELEASE_NEW = {"esr_weekly_by_country", "fgis_weekly_inspections", "psd_country_balance", "wasde_us_balance",
                    "nass_us_monthly_price", "nass_soybean_crush", "eia_weekly_ethanol"}


def _utc(s):
    if not s:
        return None
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def et(t, timed=True) -> str:
    """'Thu Dec 10, 2026, 12:00 PM ET' (or the date alone)."""
    t = t.astimezone(fr.ET) if t.tzinfo else t.replace(tzinfo=fr.ET)
    d = f"{t:%a} {t:%b} {t.day}, {t.year}"
    if not timed:
        return d
    return f"{d}, {t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'} ET"


WEEKLY_NO_RELEASE_TIME = {"eia_weekly_ethanol"}


def freshness(name, man, now):
    """Everything the page says about one dataset's vintage, as plain strings."""
    label, cal = fr.META.get(name, (name, None))
    e = man.get(name)
    out = {"name": label}
    if not e:
        out.update(status="missing", badge="Not fetched yet", latest="No data yet", released="", first="", checked="",
                   next="", note="The workflow has not saved this file yet; the workflow log says why (often a "
                                 "missing API key).")
        return out
    out["latest"] = e.get("latest_obs") or "not recorded yet (appears after the next run)"
    rel_s = e.get("release_et")
    rel = None
    if rel_s:
        timed = len(rel_s) > 10
        rel = datetime.fromisoformat(rel_s).replace(tzinfo=fr.ET)
        out["released"] = et(rel, timed)
        out["released_basis"] = e.get("release_basis", "")
    else:
        out["released"] = "Not stated by the source"
        out["released_basis"] = ""
    first = _utc(e.get("first_seen_utc") or e.get("updated_utc"))
    out["first"] = ("by " if e.get("first_seen_backfilled") or not e.get("first_seen_utc") else "") + et(first) \
        if first else "not recorded"
    checked = _utc(e.get("checked_utc"))
    out["checked"] = et(checked) if checked else "not recorded"
    nxt = fr.next_release(cal, now) if cal else {"when": None, "basis": "not on our release calendar"}
    out["next"] = (et(nxt["when"], nxt.get("timed", True)) + (f" ({nxt['basis']})" if nxt["basis"] != "USDA release calendar" else "")) \
        if nxt["when"] else nxt["basis"]
    # Was a newer release due? Count from the vintage's release (or, failing that, when we first saw it).
    out["status"], out["badge"], out["note"] = "info", "Schedule not dated", ""
    base = rel or first
    if not rel and cal and name in WEEKLY_NO_RELEASE_TIME and e.get("latest_key"):
        # EIA states no release time, and "first seen" can be days after the release (the
        # first run after a key was added, say). Use the scheduled release that follows the
        # latest week instead, so a missed newer release still shows.
        wk = datetime.fromisoformat(e["latest_key"]).replace(tzinfo=fr.ET) + timedelta(days=1)
        base = fr.next_release(cal, wk)["when"] or base
    if cal and base:
        due = fr.next_release(cal, base)
        if due["when"] is None:
            out["badge"] = "No dated schedule"
        elif name not in EACH_RELEASE_NEW:
            out["badge"] = "Annual or occasional series"
            out["note"] = "A scheduled release does not always add a new period here, so no check for a missed one."
        elif checked and due["when"] <= checked:
            out["status"], out["badge"] = "late", "Newer release not found"
            out["note"] = (f"The release schedule had a newer release on {et(due['when'], due.get('timed', True))}; "
                           f"the last check, {et(checked)}, still found the data above.")
        elif due["when"] <= now:
            out["status"], out["badge"] = "pending", "Newer release out, not checked yet"
            out["note"] = (f"A newer release was due {et(due['when'], due.get('timed', True))}, after this site's "
                           "last check. The site checks again at its next scheduled run.")
        else:
            out["status"], out["badge"] = "ok", "Up to date"
            out["note"] = "No newer release was scheduled before the last check."
    # Series without a dated calendar check: compare the newest period with the one the source's
    # usual lag says should be out by the last check.
    exp = fr.expected(name, checked) if checked and out["status"] == "info" else None
    if exp:
        rule, want = exp
        have = str(e.get("latest_key") or "")
        if want is None or (have and have >= want):
            out["status"], out["badge"] = "ok", "Up to date"
            out["note"] = rule + " The newest data expected by the last check is here."
        elif have:
            out["status"], out["badge"] = "late", "Newer data expected"
            out["note"] = (rule + f" By the last check, {et(checked)}, the file should reach {want}; it ends at "
                           f"{have}. The fetch may be failing; the workflow log says why.")
    return out


ICON = {"ok": "✓", "late": "⚠", "pending": "◷", "missing": "–", "info": "·"}


def fresh_block(names, man, now) -> str:
    """The visible freshness box above a chart or table: one entry per input file."""
    rows = []
    for n in names:
        f = freshness(n, man, now)
        basis = f' <span class="basis">({html.escape(f["released_basis"])})</span>' if f.get("released_basis") else ""
        details = (f'Released: {html.escape(f["released"])}{basis} · On this site since: {html.escape(f["first"])} · '
                   f'Last checked: {html.escape(f["checked"])} · Next release: {html.escape(f["next"])}'
                   if f["status"] != "missing" else html.escape(f["note"]))
        note = f'<br><span class="fnote">{html.escape(f["note"])}</span>' if f["note"] and f["status"] in ("late", "pending") else ""
        rows.append(f'<p class="fresh {f["status"]}"><span class="badge">{ICON[f["status"]]} {html.escape(f["badge"])}</span> '
                    f'<b>{html.escape(f["name"])}:</b> {html.escape(f["latest"])}<br>'
                    f'<span class="fdet">{details}</span>{note}</p>')
    return '<div class="freshbox">' + "".join(rows) + "</div>"


def fresh_table(man, now) -> str:
    used = []
    for c in CHARTS:
        for i in c["inputs"]:
            if i not in used:
                used.append(i)
    body = []
    for n in used:
        f = freshness(n, man, now)
        basis = f'<br><span class="basis">{html.escape(f.get("released_basis", ""))}</span>' if f.get("released_basis") else ""
        body.append(
            f'<tr class="{f["status"]}"><th>{html.escape(f["name"])}</th><td>{html.escape(f["latest"])}</td>'
            f'<td>{html.escape(f["released"])}{basis}</td><td>{html.escape(f["first"])}</td>'
            f'<td>{html.escape(f["checked"])}</td><td>{html.escape(f["next"])}</td>'
            f'<td class="st">{ICON[f["status"]]} {html.escape(f["badge"])}</td></tr>')
    return f"""<section id="freshness" class="freshsum">
<h2>Data freshness</h2>
<p class="sub">Each source's newest data, when USDA (or EIA, or the Fed) released it, when this site first picked it
up, and when it last checked. All times are U.S. Eastern. The release time comes from the source itself wherever it
states one, and the small print says where; "not stated" means the source gives none, and no date is guessed.
"On this site since" changes only when a new week, month or report arrives, not when the workflow merely runs.</p>
<div class="bs"><table class="bs fresh"><thead><tr><th>Source</th><th>Latest data</th><th>Released</th>
<th>On this site since</th><th>Last checked</th><th>Next scheduled release</th><th>Status</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></div>
</section>"""

def manifest():
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def main():
    ctx = {
        "prod": load("nass_us_production"), "mya": load("nass_us_mya_price"),
        "psd": load_psd(),
        "esr": load("esr_weekly_by_country"), "mon": load("nass_us_monthly_price"),
        "ers_feed": load("ers_feed_grains", low_memory=False), "car": load("ers_costs_returns"),
        "car_fc": load("ers_cost_forecasts"), "fiw": load("ers_farm_income"),
        "feed": load("eia_biofuel_feedstocks"), "eth": load("eia_weekly_ethanol"), "ethm": load("eia_monthly_ethanol"),
        "oil": load("ers_oil_crops", low_memory=False),
        "fert": load("mmn_illinois_production_cost", low_memory=False),
        "bids": load("mmn_indiana_grain_bids", low_memory=False),
        "crush": load("nass_soybean_crush"), "land": load("nass_land_values"),
        "idx": load("nass_price_indexes"), "prime": load("fred_prime_rate"),
        "wasde": load("wasde_us_balance"),
        "acres": load("nass_us_planted_acres"), "bcf": load("barchart_newcrop_futures"),
        "july": load("barchart_july_futures"), "diesel": load("eia_weekly_diesel"), "wbfert": load("worldbank_fertilizer"),
        "acdet": load("nass_acreage_detail"), "baseline": load("usda_baseline_planted"), "wcost": load("ers_wheat_costs"),
    }
    for k in ("car", "car_fc"):  # ERS pads some item names with spaces ("Fertilizer  ")
        if ctx[k] is not None:
            ctx[k]["Item"] = ctx[k]["Item"].astype(str).str.strip()
            # History files say "Soybean", the forecast file "Soybeans".
            ctx[k]["Commodity"] = ctx[k]["Commodity"].astype(str).str.strip().replace({"Soybean": "Soybeans"})
    man = manifest()
    by_id = {c["id"]: c for c in CHARTS}
    sections, toc = [], []
    first = True
    for gname, ids in GROUPS:
        gid = gname.lower().replace(",", "").replace(" ", "-")
        toc.append(f'<li><a href="#{gid}">{html.escape(gname)}</a><ol>')
        sections.append(f'<h2 class="group" id="{gid}">{html.escape(gname)}</h2>')
        for i in ids:
            first = render(by_id[i], ctx, man, sections, toc, first)
        toc.append("</ol></li>")
    now = datetime.now(timezone.utc)
    built = et(now)
    page = (ROOT / "site_template.html").read_text()
    page = (page.replace("{{TOC}}", "\n".join(toc)).replace("{{SECTIONS}}", "\n".join(sections))
            .replace("{{BUILT}}", built).replace("{{FRESHNESS}}", fresh_table(man, now)))
    (SITE / "index.html").write_text(page)
    print(f"site built {built}")


def style_figure(fig):
    """Theme touches the template cannot reach: panel titles from make_subplots (16px annotations) in
    primary ink, and every subplot axis styled like the first."""
    for a in fig.layout.annotations or ():
        if a.font is not None and a.font.size == 16:
            a.font = dict(size=14, color=INK)
    fig.update_xaxes(showline=True, linecolor=AXIS, ticks="outside", tickcolor=AXIS, showgrid=False)
    fig.update_yaxes(showline=True, linecolor=AXIS, ticks="outside", tickcolor=AXIS, gridcolor=GRID)
    return fig


def render(ch, ctx, man, sections, toc, first):
    """Append one chart's section and table-of-contents entry; returns whether plotly.js is still unloaded."""
    try:
        res = ch["fn"](ctx)
    except Exception as e:  # keep the site up if one chart breaks
        print(f"{ch['id']}: FAILED {e!r}")
        res = None
    updated = [et(_utc(man[i]["updated_utc"])) if man.get(i, {}).get("updated_utc") else "not yet fetched"
               for i in ch["inputs"]]
    cites = "".join(f"<li>{html.escape(CITE[s])}</li>" for s in ch["sources"])
    toc.append(f'<li><a href="#{ch["id"]}">{html.escape(ch["title"])}</a></li>')
    if res is None:
        body = ('<p class="missing">This chart appears after its data is first fetched. If it stays empty, '
                'the workflow log names the missing key or the failed download.</p>')
    else:
        fig, data = res
        csv = f"data/{ch['id']}.csv"
        data.to_csv(SITE / csv, index=False)
        if isinstance(fig, str):  # an HTML table, not a plotly figure
            body = fig + f'<p class="dl"><a href="{csv}">Download the table (CSV)</a></p>'
        else:
            style_figure(fig)
            body = fig.to_html(full_html=False, include_plotlyjs="cdn" if first else False,
                               config={"displaylogo": False, "responsive": True})
            body += f'<p class="dl"><a href="{csv}">Download the plotted data (CSV)</a></p>'
            first = False
    sections.append(f"""
<section id="{ch['id']}">
  <h3>{html.escape(ch['title'])}</h3>
  {fresh_block(ch["inputs"], man, datetime.now(timezone.utc))}
  <p>{html.escape(ch['text'])}</p>
  {body}
  <details><summary>Source and update schedule</summary>
    <ul class="cite">{cites}</ul>
    <p><b>Series:</b> {html.escape(ch['series'])}</p>
    <p><b>Updated:</b> {html.escape(ch['cadence'])} File content last changed (including revisions): {'; '.join(updated)}.</p>
  </details>
</section>""")
    return first


if __name__ == "__main__":
    main()
