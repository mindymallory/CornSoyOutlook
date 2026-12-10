"""Build the GitHub Pages site: one interactive chart per section, each with a plain-language
description, the exact series used, a full source citation, and a CSV of the plotted data.

Charts that lack their input data are listed with a note instead of failing the build.
"""
from __future__ import annotations

import html
import json
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from common import DATA, MANIFEST, ROOT

SITE = ROOT / "site"
(SITE / "data").mkdir(parents=True, exist_ok=True)

# Two series (corn, soybeans) -> categorical slots 1 and 2 of the validated reference palette.
COLOR = {"CORN": "#257de0", "SOYBEANS": "#f47230"}
GRAY = "#8a8a8a"
LABEL = {"CORN": "Corn", "SOYBEANS": "Soybeans"}

CITE = {
    "nass": ("U.S. Department of Agriculture, National Agricultural Statistics Service. Quick Stats database: "
             "Crop Production and Agricultural Prices series. https://quickstats.nass.usda.gov/"),
    "psd": ("U.S. Department of Agriculture, Foreign Agricultural Service. Production, Supply and Distribution "
            "(PSD) Online database, released with the World Agricultural Supply and Demand Estimates (WASDE). "
            "https://apps.fas.usda.gov/psdonline/"),
    "esr": ("U.S. Department of Agriculture, Foreign Agricultural Service. U.S. Export Sales Reporting (ESR) "
            "weekly data. https://apps.fas.usda.gov/export-sales/"),
    "fgis": ("U.S. Department of Agriculture, Agricultural Marketing Service, Federal Grain Inspection Service. "
             "Export Grain Inspections, yearly certificate files. "
             "https://fgisonline.ams.usda.gov/ExportGrainReport/"),
}

LAYOUT = dict(
    template="simple_white", hovermode="x unified", height=420,
    # Legend below the plot: above it, a horizontal legend covers the panel titles ("Corn", "Soybeans").
    margin=dict(l=60, r=20, t=50, b=50),
    legend=dict(orientation="h", x=0, xanchor="left", y=-0.2, yanchor="top"),
    font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", size=13),
)


def load(name, **kw):
    p = DATA / f"{name}.csv"
    return pd.read_csv(p, **kw) if p.exists() else None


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
    fig = go.Figure()
    rows = []
    for crop in ("CORN", "SOYBEANS"):
        s = psd_attr(psd, crop, "Production", "BR") / 1000
        fig.add_scatter(x=s.index, y=s.values, name=LABEL[crop], line=dict(color=COLOR[crop], width=2))
        rows.append(s.rename(crop))
    fig.update_layout(**LAYOUT, yaxis_title="Million metric tons", xaxis_title="Marketing year (PSD local year)")
    return fig, pd.concat(rows, axis=1).reset_index()


def chart_exporters(ctx):
    psd = ctx["psd"]
    if psd is None:
        return None
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Corn exports", "Soybean exports"), horizontal_spacing=0.08)
    # Color follows the country in both panels (reference palette slots in fixed order), so a
    # country keeps its color whatever its rank. Exporters outside this list fall into "Rest of world".
    country_color = {"US": "#257de0", "BR": "#f47230", "AR": "#00b894", "UP": "#f2a600", "RS": "#ee7fac",
                     "PA": "#008a17", "CA": "#6a4ce2"}
    out, shown = [], set()
    for j, crop in enumerate(("CORN", "SOYBEANS"), start=1):
        d = psd[(psd.crop == crop) & (psd.attribute == "Exports") & (psd.marketYear >= 1990)]
        latest = d.marketYear.max()
        top = [c for c in d[d.marketYear == latest].nlargest(5, "value").countryCode if c in country_color]
        top = sorted(top, key=list(country_color).index)  # same stacking order in both panels, U.S. at the bottom
        piv = d.pivot_table(index="marketYear", columns="countryCode", values="value", aggfunc="sum").fillna(0) / 1000
        piv["Rest of world"] = piv.drop(columns=top).sum(axis=1)
        names = dict(zip(d.countryCode, d.country))
        for c in top + ["Rest of world"]:
            fig.add_scatter(x=piv.index, y=piv[c], stackgroup=crop, name=names.get(c, c),
                            line=dict(width=0.5, color=country_color.get(c, GRAY)),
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


def chart_china_soy(ctx):
    esr = ctx["esr"]
    if esr is None:
        return None
    e = esr[(esr.crop == "SOYBEANS") & esr.country.astype(str).str.upper().str.startswith("CHINA")]
    wk = e.groupby(["marketYear", "weekEndingDate"], as_index=False)[["accumulatedExports", "outstandingSales"]].sum()
    wk["commit_mmt"] = (wk.accumulatedExports + wk.outstandingSales) / 1e6
    wk["week"] = week_of_my(wk.weekEndingDate, wk.marketYear)
    cur = wk.marketYear.max()
    fig = go.Figure()
    for my in range(cur - 4, cur + 1):
        d = wk[wk.marketYear == my].sort_values("week")
        if d.empty:
            continue
        label = f"{my}/{str(my + 1)[-2:]}"
        fig.add_scatter(x=d.week, y=d.commit_mmt, name=label, showlegend=False,
                        line=dict(color=COLOR["SOYBEANS"] if my == cur else GRAY, width=2.5 if my == cur else 1.2))
        # Name each line at its end instead of a legend: the prior years share one gray.
        fig.add_annotation(x=d.week.iloc[-1], y=d.commit_mmt.iloc[-1], text=label, showarrow=False,
                           xanchor="left", xshift=4, font=dict(size=11, color="#191919" if my == cur else "#666666"))
    fig.update_layout(**{**LAYOUT, "margin": dict(l=60, r=60, t=40, b=50)},
                      yaxis_title="Million metric tons committed to China",
                      xaxis_title="Week of marketing year (Sep 1 = week 1)")
    return fig, wk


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
        fig.add_scatter(x=df.index, y=df.exports_share, name="Exports", line=dict(color="#257de0", width=2),
                        legendgroup="x", showlegend=j == 1, row=1, col=j)
        fig.add_scatter(x=df.index, y=df.domestic_share,
                        name="Domestic processing (corn: food, seed and industrial, incl. ethanol; soybeans: crush)",
                        line=dict(color="#f47230", width=2), legendgroup="d", showlegend=j == 1, row=1, col=j)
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
        for key, label, color in (("WORLD", "World", GRAY), ("WORLD_EX_CN", "World excluding China", "#257de0"),
                                  ("US", "United States", "#00b894")):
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
    """Fit ln(price) = a + b / STU by least squares.

    Chosen over a + b/STU, a*STU^b, a + b*ln(STU), a + b*exp(-c*STU), a shifted hyperbola and a
    broken-stick line on corn, 2006-2025: it had the lowest leave-one-out prediction error, and the
    three-parameter forms fit no better out of sample. Price falls without bound as stocks tighten
    and levels off at exp(a) as stocks grow. Returns (a, b, r2 in price units, elbow), where elbow is
    the STU of greatest curvature with both axes scaled to the plotted ranges.
    """
    X = np.c_[np.ones_like(stu), 1 / stu]
    (a, b), *_ = np.linalg.lstsq(X, np.log(price), rcond=None)
    fitted = np.exp(a + b / stu)
    r2 = 1 - ((price - fitted) ** 2).sum() / ((price - price.mean()) ** 2).sum()
    g = np.linspace(stu.min() - 1, stu.max() + 1, 2001)
    f = np.exp(a + b / g)
    gx, fy = g / (g.max() - g.min()), f / (price.max() - price.min())
    d1 = np.gradient(fy, gx)
    d2 = np.gradient(d1, gx)
    elbow = g[np.argmax(np.abs(d2) / (1 + d1 ** 2) ** 1.5)]
    return a, b, r2, elbow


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
                        marker=dict(size=9, color=COLOR[crop]), name=LABEL[crop],
                        hovertemplate="%{customdata}: %{x:.1f}% stocks-to-use, $%{y:.2f}/bu<extra></extra>",
                        customdata=[f"{y}/{str(y + 1)[-2:]}" for y in df.index], row=1, col=j)
        if crop == "CORN" and len(df) >= 8:
            x, y = df.stocks_to_use_pct.to_numpy(), df.mya_price_usd_bu.to_numpy()
            a, b, r2, elbow = fit_stu_price(x, y)
            g = np.linspace(x.min() - 0.5, x.max() + 0.5, 200)
            first, last = df.index.min(), df.index.max()
            fig.add_scatter(x=g, y=np.exp(a + b / g), mode="lines", line=dict(color=GRAY, width=2),
                            name=f"Corn fit, {first}-{str(last)[-2:]}: price = exp({a:.2f} + {b:.2f} / STU)",
                            hovertemplate="Fitted: %{x:.1f}% → $%{y:.2f}/bu<extra></extra>", row=1, col=j)
            fig.add_annotation(x=elbow, y=float(np.exp(a + b / elbow)), text=f"Bend near {elbow:.1f}%<br>R² = {r2:.2f}",
                               showarrow=True, arrowhead=0, ax=60, ay=-50, font=dict(size=12), row=1, col=j)
            df = df.assign(fitted_price=np.exp(a + b / df.stocks_to_use_pct))
        out.append(df.assign(crop=crop).reset_index(names="marketYear"))
    fig.update_layout(**{**LAYOUT, "hovermode": "closest", "height": 480})
    fig.update_xaxes(title_text="U.S. ending stocks, % of total use")
    fig.update_yaxes(title_text="Marketing-year average price ($/bu)", row=1, col=1)
    return fig, pd.concat(out)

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
         title="Brazil corn and soybean production",
         text="USDA's estimates of Brazil's corn and soybean crops by marketing year, in million metric tons. "
              "Brazil's corn total includes the second-crop (safrinha) corn planted after soybeans. "
              "Conab, Brazil's national supply company, publishes its own monthly estimates, which can differ from USDA's.",
         series="PSD commodity 0440000 (corn), 2222000 (soybeans); country BR; attribute Production.",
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
         title="U.S. soybean export commitments to China",
         text="Cumulative soybean commitments (shipments plus outstanding sales) to China by week of the marketing "
              "year, current year against the four before it.",
         series="ESR commodity 801, destination China.",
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
    dict(id="stocks-price", fn=chart_stu_price, sources=["psd", "nass"],
         inputs=["psd_country_balance", "nass_us_mya_price"],
         title="U.S. stocks-to-use and the season-average price",
         text="Each point is a marketing year since 2006/07, labeled by its starting year. Tighter stocks relative to "
              "use go with higher season-average prices, and the response is nonlinear. The gray curve fits "
              "ln(price) = a + b / stocks-to-use to corn by least squares and is re-estimated every time the data "
              "update. Among the forms compared (a + b/STU, a*STU^b, a + b*ln STU, a + b*exp(-c*STU), a shifted "
              "hyperbola and a broken-stick line), it had the lowest leave-one-out prediction error; the "
              "three-parameter forms did no better out of sample. The marked bend is the point of greatest "
              "curvature on the chart's scales. Prices are nominal, so the early years sit low partly because "
              "the general price level was lower. Twenty observations do not pin down the bend precisely: a "
              "broken-stick fit puts the break anywhere from about 8% to 13% in bootstrap resamples.",
         series="PSD U.S. Ending Stocks / (Domestic Consumption + Exports); NASS marketing-year average price.",
         cadence="Monthly with WASDE; prices when NASS finalizes them."),
]


def manifest():
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def main():
    ctx = {
        "prod": load("nass_us_production"), "mya": load("nass_us_mya_price"),
        "psd": load("psd_country_balance", dtype={"commodityCode": str}),
        "esr": load("esr_weekly_by_country"),
    }
    man = manifest()
    sections, toc = [], []
    first = True
    for ch in CHARTS:
        try:
            res = ch["fn"](ctx)
        except Exception as e:  # keep the site up if one chart breaks
            print(f"{ch['id']}: FAILED {e!r}")
            res = None
        updated = [man.get(i, {}).get("updated_utc", "not yet fetched")[:10] for i in ch["inputs"]]
        cites = "".join(f"<li>{html.escape(CITE[s])}</li>" for s in ch["sources"])
        toc.append(f'<li><a href="#{ch["id"]}">{html.escape(ch["title"])}</a></li>')
        if res is None:
            body = '<p class="missing">Data for this chart has not been fetched yet.</p>'
        else:
            fig, data = res
            csv = f"data/{ch['id']}.csv"
            data.to_csv(SITE / csv, index=False)
            body = fig.to_html(full_html=False, include_plotlyjs="cdn" if first else False,
                               config={"displaylogo": False, "responsive": True})
            body += f'<p class="dl"><a href="{csv}">Download the plotted data (CSV)</a></p>'
            first = False
        sections.append(f"""
<section id="{ch['id']}">
  <h2>{html.escape(ch['title'])}</h2>
  <p>{html.escape(ch['text'])}</p>
  {body}
  <details><summary>Source and update schedule</summary>
    <ul class="cite">{cites}</ul>
    <p><b>Series:</b> {html.escape(ch['series'])}</p>
    <p><b>Updated:</b> {html.escape(ch['cadence'])} Data last changed: {', '.join(updated)}.</p>
  </details>
</section>""")
    built = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    page = (ROOT / "site_template.html").read_text()
    page = page.replace("{{TOC}}", "\n".join(toc)).replace("{{SECTIONS}}", "\n".join(sections)).replace("{{BUILT}}", built)
    (SITE / "index.html").write_text(page)
    print(f"site built {built}")


if __name__ == "__main__":
    main()
