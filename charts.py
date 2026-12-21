"""Visual summary of tracker.db. Writes PNGs to charts/ and prints a summary table.

Run:  .venv/bin/python charts.py

No API calls. Uses each post's latest snapshot.

Confound handling (see CLAUDE.md): insights are lifetime cumulative, so raw
counts grow with post age. We keep only posts at least MIN_AGE_DAYS old at
snapshot time and compare engagement rate (total_interactions / reach), not
raw counts. The age filter also drops the near-daily October 2026 era.

Data-quality filter: posts with views = 0 are dropped. That is every 2023
FEED post and most of 2024's — Meta has no impression data for them, so
reach is tiny and interactions/reach runs past 100%. No reel is affected.
"""

import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from db import DB_PATH

CHARTS_DIR = Path(__file__).resolve().parent / "charts"
MIN_AGE_DAYS = 30

# Reference palette (light mode): see dataviz skill references/palette.md.
SURFACE = "#fcfcfb"
TEXT = "#0b0b0b"
TEXT_MUTED = "#52514e"
GRID = "#e4e3df"
TYPE_COLORS = {"REELS": "#d30f1f", "FEED": "#a3a29d"}  # brand red vs neutral gray
# Sequential red ramp built around brand red #d30f1f, light -> dark.
RED_RAMP = ["#f4a3a8", "#e8545e", "#d30f1f", "#7d0912"]
# Post year (older = lighter).
YEAR_COLORS = dict(zip((2023, 2024, 2025, 2026), RED_RAMP))

# Gap since previous post is computed over ALL posts (any type, any age),
# so a post's predecessor is never dropped by the filters.
QUERY = """
WITH latest AS (
  SELECT s.* FROM snapshots s
  JOIN (SELECT media_id, MAX(snapshot_id) AS sid FROM snapshots GROUP BY media_id) l
    ON s.snapshot_id = l.sid
),
ordered AS (
  SELECT media_id, posted_at,
         (julianday(posted_at) - julianday(LAG(posted_at) OVER (ORDER BY posted_at))) * 24
           AS hours_since_prev
  FROM posts
)
SELECT p.media_id, p.media_product_type, p.posted_at,
       CAST(strftime('%Y', p.posted_at) AS INTEGER) AS year,
       o.hours_since_prev,
       julianday(s.captured_at) - julianday(p.posted_at) AS age_days,
       s.reach, s.views, s.total_interactions, s.like_count, s.comments_count,
       s.saved, s.shares, s.follows, s.profile_visits,
       s.reels_avg_watch_time_ms, s.reels_total_watch_time_ms, s.reels_skip_rate_pct,
       d.duration_s
FROM posts p
JOIN latest s USING (media_id)
JOIN ordered o USING (media_id)
LEFT JOIN reel_durations d USING (media_id)
"""


def load_rows():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(QUERY)]
    conn.close()
    for r in rows:
        r["engagement_rate"] = r["total_interactions"] / r["reach"] if r["reach"] else None
        if r["reels_avg_watch_time_ms"] is not None:
            r["avg_watch_s"] = r["reels_avg_watch_time_ms"] / 1000
    return rows


def ranks(values):
    """Average ranks (ties share the mean rank), for Spearman."""
    values = np.asarray(values, dtype=float)
    order = values.argsort()
    r = np.empty(len(values))
    r[order] = np.arange(1, len(values) + 1)
    for v in np.unique(values):
        mask = values == v
        r[mask] = r[mask].mean()
    return r


def pearson(x, y):
    return float(np.corrcoef(x, y)[0, 1])


def spearman(x, y):
    return pearson(ranks(x), ranks(y))


def style_axes(ax, title, subtitle=None):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_MUTED, labelsize=9)
    ax.xaxis.label.set_color(TEXT_MUTED)
    ax.yaxis.label.set_color(TEXT_MUTED)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    pad = 10 + 13 * (subtitle.count("\n") + 1) if subtitle else 8
    ax.set_title(title, loc="left", color=TEXT, fontsize=12, fontweight="bold", pad=pad)
    if subtitle:
        ax.text(0, 1.02, subtitle, transform=ax.transAxes, color=TEXT_MUTED, fontsize=9, va="bottom")


def new_figure():
    fig, ax = plt.subplots(figsize=(8, 5), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    return fig, ax


def save(fig, name):
    path = CHARTS_DIR / name
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
    print(f"  wrote {path.relative_to(CHARTS_DIR.parent)}")


def scatter_by_year(ax, rows, x_key, y_key):
    for year, color in YEAR_COLORS.items():
        pts = [r for r in rows if r["year"] == year]
        if pts:
            ax.scatter([r[x_key] for r in pts], [r[y_key] for r in pts], s=42, color=color,
                       edgecolors=SURFACE, linewidths=1.5, label=f"{year} (n={len(pts)})", zorder=3)
    ax.legend(title="Posted", frameon=False, fontsize=8, title_fontsize=8, labelcolor=TEXT_MUTED)


# 2024 reels form a separate cluster (low reach, low skip rate, high engagement),
# so pooled correlations mix two regimes. Report each era separately too.
ERAS = {"2024": lambda r: r["year"] <= 2024, "2025–26": lambda r: r["year"] >= 2025}
ERA_LINE_COLORS = {"2024": YEAR_COLORS[2024], "2025–26": YEAR_COLORS[2026]}


def spearman_by_era(rows, x_key, y_key):
    out = {}
    for era, keep in ERAS.items():
        sub = [r for r in rows if keep(r)]
        out[era] = (len(sub), spearman([r[x_key] for r in sub], [r[y_key] for r in sub]))
    return out


def chart_gap_vs_engagement(reels):
    pts = [r for r in reels if r["hours_since_prev"] and r["hours_since_prev"] > 0]
    x = np.array([r["hours_since_prev"] for r in pts])
    y = np.array([r["engagement_rate"] for r in pts])
    logx = np.log10(x)
    stats = {"n": len(pts), "pearson_raw": pearson(x, y), "pearson_log": pearson(logx, y), "spearman": spearman(x, y),
             "by_era": spearman_by_era(pts, "hours_since_prev", "engagement_rate")}

    fig, ax = new_figure()
    scatter_by_year(ax, pts, "hours_since_prev", "engagement_rate")
    slope, intercept = np.polyfit(logx, y, 1)
    xs = np.logspace(logx.min(), logx.max(), 100)
    ax.plot(xs, slope * np.log10(xs) + intercept, color=TEXT_MUTED, linewidth=2, linestyle="--", zorder=2)
    ax.set_xscale("log")
    ax.set_xlabel("Hours since previous post (any type, log scale)")
    ax.set_ylabel("Engagement rate (interactions / reach)")
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    style_axes(ax, "Gap since previous post vs engagement rate — reels",
               f"n={stats['n']}  ·  Pearson r={stats['pearson_raw']:.2f} (raw hours), "
               f"{stats['pearson_log']:.2f} (log hours)  ·  Spearman ρ={stats['spearman']:.2f}  ·  trend fit on log hours\n"
               + "Within era: " + "  ·  ".join(f"{e} ρ={rho:.2f} (n={n})" for e, (n, rho) in stats["by_era"].items()))
    save(fig, "1_gap_vs_engagement_reels.png")
    return stats


def p90(vals):
    return statistics.quantiles(vals, n=10, method="inclusive")[8]


DISTRIBUTION_PANELS = [
    ("reach", "Reach", "{:,.0f}"),
    ("total_interactions", "Total interactions", "{:,.0f}"),
    ("engagement_rate", "Engagement rate", "{:.1%}"),
]


def chart_distribution_by_type(rows):
    """Long-tailed: show every post plus median and p90, not medians alone."""
    types = ["REELS", "FEED"]
    rng = np.random.default_rng(0)  # fixed jitter so reruns don't churn
    fig, axes = plt.subplots(1, len(DISTRIBUTION_PANELS), figsize=(12, 5.5), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    out = {}
    for ax, (key, label, fmt) in zip(axes, DISTRIBUTION_PANELS):
        data = [[r[key] for r in rows if r["media_product_type"] == t] for t in types]
        ax.boxplot(data, positions=range(len(types)), widths=0.5, whis=(10, 90), showfliers=False,
                   medianprops={"color": TEXT, "linewidth": 2},
                   boxprops={"color": TEXT_MUTED}, whiskerprops={"color": TEXT_MUTED},
                   capprops={"color": TEXT_MUTED}, zorder=2)
        for i, (t, vals) in enumerate(zip(types, data)):
            ax.scatter(i + rng.uniform(-0.18, 0.18, len(vals)), vals, s=22, color=TYPE_COLORS[t],
                       alpha=0.75, edgecolors=SURFACE, linewidths=0.8, zorder=3)
            med, top = statistics.median(vals), p90(vals)
            out[(key, t)] = (len(vals), med, top, max(vals))
            ax.text(i + 0.3, med, f"med {fmt.format(med)}", color=TEXT, fontsize=8, va="center")
            ax.text(i + 0.3, top, f"p90 {fmt.format(top)}", color=TEXT_MUTED, fontsize=8, va="center")
        ax.set_yscale("log")
        if key == "engagement_rate":
            ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
        else:
            ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.set_xticks(range(len(types)), [f"{t}\nn={len(d)}" for t, d in zip(types, data)])
        ax.set_xlim(-0.6, len(types) - 0.1)
        ax.grid(axis="x", visible=False)
        style_axes(ax, f"{label} (log scale)")
    fig.suptitle("Distribution by post type — every post shown", x=0.01, ha="left",
                 color=TEXT, fontsize=13, fontweight="bold")
    fig.text(0.01, 0.905, "Box = 25th–75th pct  ·  whiskers = 10th–90th pct  ·  dots = individual posts  ·  "
             f"posts ≥ {MIN_AGE_DAYS} days old with views > 0", color=TEXT_MUTED, fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    fig.savefig(CHARTS_DIR / "2_distribution_by_type.png", facecolor=SURFACE)
    plt.close(fig)
    print("  wrote charts/2_distribution_by_type.png")
    return out


# Age buckets for immature 2026 posts; sequential red, young = light.
AGE_BUCKETS = [("< 7 days", 0, 7, RED_RAMP[0]), ("7–29 days", 7, 30, RED_RAMP[1]),
               ("30–89 days", 30, 90, RED_RAMP[2]), ("90+ days", 90, float("inf"), RED_RAMP[3])]


def age_bucket(r):
    return next(b for b in AGE_BUCKETS if b[1] <= r["age_days"] < b[2])


def chart_2026_skip_vs_reach(reels):
    x = [r["reels_skip_rate_pct"] for r in reels]
    y = [r["reach"] for r in reels]
    settled = [r for r in reels if r["age_days"] >= 30]
    stats = {"n": len(reels), "spearman": spearman(x, y), "n_settled": len(settled),
             "spearman_settled": spearman([r["reels_skip_rate_pct"] for r in settled], [r["reach"] for r in settled])}

    fig, ax = new_figure()
    for label, lo, hi, color in AGE_BUCKETS:
        pts = [r for r in reels if lo <= r["age_days"] < hi]
        if pts:
            ax.scatter([r["reels_skip_rate_pct"] for r in pts], [r["reach"] for r in pts], s=48, color=color,
                       edgecolors=SURFACE, linewidths=1.5, label=f"{label} (n={len(pts)})", zorder=3)
    slope, intercept = np.polyfit(x, np.log10(y), 1)
    xs = np.linspace(min(x), max(x), 100)
    ax.plot(xs, 10 ** (slope * xs + intercept), color=TEXT_MUTED, linewidth=2, linestyle="--", zorder=2)
    ax.set_yscale("log")
    # Range spans ~1.5 decades: label 1-2-5 steps instead of matplotlib's 10^n minors.
    ax.yaxis.set_major_locator(matplotlib.ticker.LogLocator(subs=(1, 2, 5)))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("Skip rate (% of views skipped in first 3 s)")
    ax.set_ylabel("Reach so far (log scale)")
    ax.legend(title="Post age", frameon=False, fontsize=8, title_fontsize=8, labelcolor=TEXT_MUTED)
    style_axes(ax, "Skip rate vs reach — 2026 reels (immature)",
               f"n={stats['n']}, no age filter  ·  Spearman ρ={stats['spearman']:.2f}  ·  "
               f"≥30 days only: ρ={stats['spearman_settled']:.2f} (n={stats['n_settled']})\n"
               "Young posts' reach is still growing — read direction, not magnitude  ·  dashed = trend, fit on log reach")
    save(fig, "5_skip_rate_vs_reach_2026.png")
    return stats


def chart_2026_watch_time(reels, baseline_s):
    vals = [r["avg_watch_s"] for r in reels]
    med = statistics.median(vals)
    above = sum(v > baseline_s for v in vals)

    fig, ax = new_figure()
    bins = np.arange(0, max(vals) + 1, 1)
    stacks = [[r["avg_watch_s"] for r in reels if lo <= r["age_days"] < hi] for _, lo, hi, _ in AGE_BUCKETS]
    ax.hist(stacks, bins=bins, stacked=True, color=[b[3] for b in AGE_BUCKETS],
            label=[f"{b[0]} (n={len(s)})" for b, s in zip(AGE_BUCKETS, stacks)],
            edgecolor=SURFACE, linewidth=2, zorder=3)
    # The two medians sit ~0.2 s apart, so they're identified in the legend, not by inline labels.
    ax.axvline(baseline_s, color=TEXT_MUTED, linewidth=2, linestyle=":", zorder=4, label=f"All-time median {baseline_s:.1f} s")
    ax.axvline(med, color=TEXT, linewidth=2, linestyle="--", zorder=4, label=f"2026 median {med:.1f} s")
    ax.set_xlabel("Average watch time per reel (seconds, 1 s bins)")
    ax.set_ylabel("Number of reels")
    ax.grid(axis="x", visible=False)
    ax.legend(title="Post age", frameon=False, fontsize=8, title_fontsize=8, labelcolor=TEXT_MUTED, loc="center right")
    style_axes(ax, "Average watch time — 2026 reels (immature) vs all-time baseline",
               f"n={len(vals)}, no age filter  ·  {above} of {len(vals)} above the {baseline_s:.1f} s baseline  ·  "
               "baseline = median of reels ≥30 days old with views > 0")
    save(fig, "6_avg_watch_time_2026.png")
    by_bucket = {b[0]: (len(s), statistics.median(s)) for b, s in zip(AGE_BUCKETS, stacks) if s}
    return {"n": len(vals), "median": med, "above": above, "by_bucket": by_bucket}


def chart_skip_vs_reach(reels):
    x = np.array([r["reels_skip_rate_pct"] for r in reels])
    y = np.array([r["reach"] for r in reels])
    stats = {"n": len(reels), "spearman": spearman(x, y), "pearson_log_reach": pearson(x, np.log10(y)),
             "by_era": spearman_by_era(reels, "reels_skip_rate_pct", "reach")}

    fig, ax = new_figure()
    scatter_by_year(ax, reels, "reels_skip_rate_pct", "reach")
    # One trend line per era: a pooled line would average two opposite slopes.
    for era, keep in ERAS.items():
        sub = [r for r in reels if keep(r)]
        ex = np.array([r["reels_skip_rate_pct"] for r in sub])
        slope, intercept = np.polyfit(ex, np.log10([r["reach"] for r in sub]), 1)
        xs = np.linspace(ex.min(), ex.max(), 100)
        ys = 10 ** (slope * xs + intercept)
        ax.plot(xs, ys, color=ERA_LINE_COLORS[era], linewidth=2, linestyle="--", zorder=2)
        ax.text(xs[-1], ys[-1], f" {era}", color=TEXT, fontsize=9, va="center")
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.set_xlabel("Skip rate (% of views skipped in first 3 s)")
    ax.set_ylabel("Reach (log scale)")
    style_axes(ax, "Skip rate vs reach — reels",
               f"n={stats['n']}  ·  Spearman ρ={stats['spearman']:.2f}  ·  "
               f"Pearson r={stats['pearson_log_reach']:.2f} (vs log reach)  ·  pooled\n"
               + "Within era: " + "  ·  ".join(f"{e} ρ={rho:.2f} (n={n})" for e, (n, rho) in stats["by_era"].items())
               + "  ·  dashed = trend per era, fit on log reach")
    save(fig, "3_skip_rate_vs_reach_reels.png")
    return stats


LENGTH_BINS = [(0, 15, "< 15 s"), (15, 30, "15–29 s"), (30, 60, "30–59 s"), (60, float("inf"), "60 s +")]


def chart_length_vs_skip(reels):
    """Reel length (from durations.py) vs skip rate. No age filter: skip rate is a
    rate, not a cumulative count, so it doesn't grow with post age."""
    pts = [r for r in reels if r["duration_s"] and r["reels_skip_rate_pct"] is not None]
    x = np.array([r["duration_s"] for r in pts])
    y = np.array([r["reels_skip_rate_pct"] for r in pts])
    stats = {"n": len(pts), "spearman": spearman(x, y),
             "by_era": spearman_by_era(pts, "duration_s", "reels_skip_rate_pct"),
             "by_bin": {}}
    for lo, hi, label in LENGTH_BINS:
        vals = [r["reels_skip_rate_pct"] for r in pts if lo <= r["duration_s"] < hi]
        if vals:
            stats["by_bin"][label] = (len(vals), statistics.median(vals))

    fig, ax = new_figure()
    scatter_by_year(ax, pts, "duration_s", "reels_skip_rate_pct")
    for era, keep in ERAS.items():
        sub = [r for r in pts if keep(r)]
        ex = np.array([r["duration_s"] for r in sub])
        slope, intercept = np.polyfit(np.log10(ex), [r["reels_skip_rate_pct"] for r in sub], 1)
        xs = np.geomspace(ex.min(), ex.max(), 100)
        ys = slope * np.log10(xs) + intercept
        ax.plot(xs, ys, color=ERA_LINE_COLORS[era], linewidth=2, linestyle="--", zorder=2)
        ax.text(xs[-1], ys[-1], f" {era}", color=TEXT, fontsize=9, va="center")
    ax.set_xscale("log")
    ax.set_xticks([5, 10, 15, 30, 60, 120])
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g} s"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("Reel length (seconds, log scale)")
    ax.set_ylabel("Skip rate (% of views skipped in first 3 s)")
    style_axes(ax, "Reel length vs skip rate — reels",
               f"n={stats['n']}  ·  Spearman ρ={stats['spearman']:.2f} pooled  ·  "
               + "Within era: " + "  ·  ".join(f"{e} ρ={rho:.2f} (n={n})" for e, (n, rho) in stats["by_era"].items())
               + "\nAll ages (skip rate doesn't accumulate)  ·  dashed = trend per era, fit on log length")
    save(fig, "7_length_vs_skip_rate_reels.png")
    return stats


def chart_2026_length_vs_skip(reels):
    """2026 reels only: one era, so a single series and a single trend line."""
    pts = [r for r in reels if r["duration_s"] and r["reels_skip_rate_pct"] is not None]
    x = np.array([r["duration_s"] for r in pts])
    y = np.array([r["reels_skip_rate_pct"] for r in pts])
    short = [r["reels_skip_rate_pct"] for r in pts if r["duration_s"] < 15]
    longer = [r["reels_skip_rate_pct"] for r in pts if r["duration_s"] >= 15]
    stats = {"n": len(pts), "n_missing": len(reels) - len(pts), "spearman": spearman(x, y),
             "short": (len(short), statistics.median(short)), "longer": (len(longer), statistics.median(longer))}

    fig, ax = new_figure()
    ax.scatter(x, y, s=48, color=TYPE_COLORS["REELS"], edgecolors=SURFACE, linewidths=1.5, zorder=3)
    slope, intercept = np.polyfit(np.log10(x), y, 1)
    xs = np.geomspace(x.min(), x.max(), 100)
    ax.plot(xs, slope * np.log10(xs) + intercept, color=TEXT_MUTED, linewidth=2, linestyle="--", zorder=2)
    ax.axvline(15, color=GRID, linewidth=2, zorder=1)
    ax.set_xscale("log")
    ax.set_xticks([5, 10, 15, 30, 60])
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g} s"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("Reel length (seconds, log scale)")
    ax.set_ylabel("Skip rate (% of views skipped in first 3 s)")
    style_axes(ax, "Reel length vs skip rate — 2026 reels",
               f"n={stats['n']}  ·  Spearman ρ={stats['spearman']:.2f}  ·  "
               f"median skip: < 15 s {stats['short'][1]:.1f}% (n={stats['short'][0]}), "
               f"≥ 15 s {stats['longer'][1]:.1f}% (n={stats['longer'][0]})\n"
               "All ages (skip rate doesn't accumulate)  ·  dashed = trend, fit on log length")
    save(fig, "8_length_vs_skip_rate_2026.png")
    return stats


def chart_2026_length_vs_reach(reels):
    """2026 reels: length vs reach. Reach is cumulative, so colour by post age (as
    in chart 5) and report the >=30-day subset separately."""
    pts = [r for r in reels if r["duration_s"]]
    settled = [r for r in pts if r["age_days"] >= 30]
    x = np.array([r["duration_s"] for r in pts])
    y = np.array([r["reach"] for r in pts])
    stats = {"n": len(pts), "spearman": spearman(x, y), "n_settled": len(settled),
             "spearman_settled": spearman([r["duration_s"] for r in settled], [r["reach"] for r in settled]),
             "by_bin": {}}
    for lo, hi, label in ((0, 10, "< 10 s"), (10, 15, "10–14 s"), (15, float("inf"), "15 s +")):
        vals = [r["reach"] for r in settled if lo <= r["duration_s"] < hi]
        if vals:
            stats["by_bin"][label] = (len(vals), statistics.median(vals))

    fig, ax = new_figure()
    for label, lo, hi, color in AGE_BUCKETS:
        sub = [r for r in pts if lo <= r["age_days"] < hi]
        if sub:
            ax.scatter([r["duration_s"] for r in sub], [r["reach"] for r in sub], s=48, color=color,
                       edgecolors=SURFACE, linewidths=1.5, label=f"{label} (n={len(sub)})", zorder=3)
    slope, intercept = np.polyfit(np.log10(x), np.log10(y), 1)
    xs = np.geomspace(x.min(), x.max(), 100)
    ax.plot(xs, 10 ** (slope * np.log10(xs) + intercept), color=TEXT_MUTED, linewidth=2, linestyle="--", zorder=2)
    ax.axvline(15, color=GRID, linewidth=2, zorder=1)
    ax.set_xscale("log")
    ax.set_xticks([5, 10, 15, 30, 60])
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g} s"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(matplotlib.ticker.LogLocator(subs=(1, 2, 5)))
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.yaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("Reel length (seconds, log scale)")
    ax.set_ylabel("Reach so far (log scale)")
    ax.legend(title="Post age", frameon=False, fontsize=8, title_fontsize=8, labelcolor=TEXT_MUTED)
    bins = "  ·  ".join(f"{b} {m:,.0f} (n={n})" for b, (n, m) in stats["by_bin"].items())
    style_axes(ax, "Reel length vs reach — 2026 reels (immature)",
               f"n={stats['n']}, no age filter  ·  Spearman ρ={stats['spearman']:.2f}  ·  "
               f"≥30 days only: ρ={stats['spearman_settled']:.2f} (n={stats['n_settled']})\n"
               f"Median reach, ≥30 days old: {bins}")
    save(fig, "9_length_vs_reach_2026.png")
    return stats


def chart_watch_time_hist(reels):
    vals = [r["avg_watch_s"] for r in reels]
    med = statistics.median(vals)
    fig, ax = new_figure()
    bins = np.arange(0, max(vals) + 1, 1)
    ax.hist(vals, bins=bins, color=TYPE_COLORS["REELS"], edgecolor=SURFACE, linewidth=2, zorder=3)
    ax.axvline(med, color=TEXT, linewidth=2, linestyle="--", zorder=4)
    ax.text(med, ax.get_ylim()[1] * 0.95, f"  median {med:.1f} s", color=TEXT, fontsize=10, va="top")
    ax.set_xlabel("Average watch time per reel (seconds, 1 s bins)")
    ax.set_ylabel("Number of reels")
    ax.grid(axis="x", visible=False)
    style_axes(ax, "Distribution of average watch time — reels",
               f"n={len(vals)}  ·  range {min(vals):.1f}–{max(vals):.1f} s  ·  "
               f"middle half {statistics.quantiles(vals, n=4)[0]:.1f}–{statistics.quantiles(vals, n=4)[2]:.1f} s")
    save(fig, "4_avg_watch_time_hist_reels.png")
    return med


SUMMARY_METRICS = [
    ("reach", "{:,.0f}"), ("views", "{:,.0f}"), ("total_interactions", "{:,.0f}"),
    ("engagement_rate", "{:.1%}"), ("like_count", "{:,.0f}"), ("comments_count", "{:,.0f}"),
    ("saved", "{:,.0f}"), ("shares", "{:,.0f}"),
    ("follows", "{:,.0f}"), ("profile_visits", "{:,.0f}"),
    ("avg_watch_s", "{:.1f} s"), ("reels_skip_rate_pct", "{:.1f}%"),
]


def print_summary(rows):
    by_type = defaultdict(list)
    for r in rows:
        by_type[r["media_product_type"]].append(r)
    print(f"\n{'metric':<20} {'type':<6} {'n':>4} {'median':>10} {'p90':>10} {'range':>24}")
    for key, fmt in SUMMARY_METRICS:
        for t in ("REELS", "FEED"):
            vals = [r[key] for r in by_type[t] if r.get(key) is not None]
            if not vals:
                continue
            rng = f"{fmt.format(min(vals))} – {fmt.format(max(vals))}"
            print(f"{key:<20} {t:<6} {len(vals):>4} {fmt.format(statistics.median(vals)):>10} "
                  f"{fmt.format(p90(vals)):>10} {rng:>24}")


def main():
    CHARTS_DIR.mkdir(exist_ok=True)
    all_rows = load_rows()
    aged = [r for r in all_rows if r["age_days"] >= MIN_AGE_DAYS and r["engagement_rate"] is not None]
    rows = [r for r in aged if r["views"]]
    reels = [r for r in rows if r["media_product_type"] == "REELS"]

    print(f"Posts in db: {len(all_rows)}")
    print(f"After age filter (>= {MIN_AGE_DAYS} days old at snapshot): {len(aged)}")
    print(f"After dropping views = 0 (no Meta impression data): {len(rows)} "
          f"({len(reels)} REELS, {len(rows) - len(reels)} FEED)")
    print(f"Newest post kept: {max(r['posted_at'] for r in rows)}\n")

    gap = chart_gap_vs_engagement(reels)
    dist = chart_distribution_by_type(rows)
    skip = chart_skip_vs_reach(reels)
    watch_med = chart_watch_time_hist(reels)

    # 2026 only, no age filter: the current era, still maturing.
    reels_2026 = [r for r in all_rows if r["media_product_type"] == "REELS" and r["year"] == 2026 and r["views"]]
    skip_2026 = chart_2026_skip_vs_reach(reels_2026)
    watch_2026 = chart_2026_watch_time(reels_2026, watch_med)

    all_reels = [r for r in all_rows if r["media_product_type"] == "REELS" and r["views"]]
    length = chart_length_vs_skip(all_reels)
    length_2026 = chart_2026_length_vs_skip(reels_2026)
    length_reach = chart_2026_length_vs_reach(reels_2026)

    print(f"\nGap vs engagement (reels, n={gap['n']}): Pearson r={gap['pearson_raw']:.3f} raw hours, "
          f"{gap['pearson_log']:.3f} log hours; Spearman ρ={gap['spearman']:.3f}")
    print("  within era: " + ", ".join(f"{e} ρ={rho:.3f} (n={n})" for e, (n, rho) in gap["by_era"].items()))
    for key, label, fmt in DISTRIBUTION_PANELS:
        for t in ("REELS", "FEED"):
            n, m, top, mx = dist[(key, t)]
            print(f"{label} {t} (n={n}): median {fmt.format(m)}, p90 {fmt.format(top)}, max {fmt.format(mx)}")
    print(f"Skip rate vs reach (reels, n={skip['n']}): Spearman ρ={skip['spearman']:.3f}; "
          f"Pearson r vs log reach={skip['pearson_log_reach']:.3f}")
    print("  within era: " + ", ".join(f"{e} ρ={rho:.3f} (n={n})" for e, (n, rho) in skip["by_era"].items()))
    print(f"Median avg watch time (reels): {watch_med:.1f} s")
    print(f"\n2026 reels, no age filter (IMMATURE, n={skip_2026['n']}):")
    print(f"  skip rate vs reach: Spearman ρ={skip_2026['spearman']:.3f}; "
          f"≥30 days only ρ={skip_2026['spearman_settled']:.3f} (n={skip_2026['n_settled']})")
    print(f"  avg watch time: median {watch_2026['median']:.1f} s vs {watch_med:.1f} s baseline; "
          f"{watch_2026['above']} of {watch_2026['n']} above")
    print("  by age: " + ", ".join(f"{b} median {m:.1f} s (n={n})" for b, (n, m) in watch_2026["by_bucket"].items()))
    print(f"\nReel length vs skip rate (all ages, n={length['n']}): Spearman ρ={length['spearman']:.3f}")
    print("  within era: " + ", ".join(f"{e} ρ={rho:.3f} (n={n})" for e, (n, rho) in length["by_era"].items()))
    print("  median skip by length: " + ", ".join(f"{b} {m:.1f}% (n={n})" for b, (n, m) in length["by_bin"].items()))
    print(f"2026 reels: Spearman ρ={length_2026['spearman']:.3f} (n={length_2026['n']}, "
          f"{length_2026['n_missing']} without a length); median skip < 15 s {length_2026['short'][1]:.1f}% "
          f"(n={length_2026['short'][0]}), ≥ 15 s {length_2026['longer'][1]:.1f}% (n={length_2026['longer'][0]})")
    print(f"2026 length vs reach: Spearman ρ={length_reach['spearman']:.3f} (n={length_reach['n']}); "
          f"≥30 days ρ={length_reach['spearman_settled']:.3f} (n={length_reach['n_settled']}); median reach ≥30 days: "
          + ", ".join(f"{b} {m:,.0f} (n={n})" for b, (n, m) in length_reach["by_bin"].items()))
    print_summary(rows)


if __name__ == "__main__":
    main()
