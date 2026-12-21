# Lankfords tracker

Tracks Instagram post performance over time via the Instagram Graph API
(Instagram Login, `graph.instagram.com`). Python stdlib only; data in local SQLite.

## Scripts
- `verify.py` — confirm the token belongs to the expected account.
- `discover.py` — print what `/me/media` and `/insights` return (first page only).
- `collect.py` — append one snapshot per post to `tracker.db`. ~1 + N API calls.
- `durations.py` — fill `reel_durations` (reel length in s, read from the MP4
  header via `media_url`; the API has no duration field). ~1 API call per 25
  posts; only fetches reels not yet stored. Some reels have no `media_url`.
- `charts.py` — PNGs in `charts/` (gitignored, regenerated) + summary table. No API
  calls. Needs matplotlib: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`,
  then `.venv/bin/python charts.py`.

## Token safety
All API access goes through `ig_client.py`. Never print, log, or store the token
or app secret; `IGClient.redact()` scrubs them from error text, and paging URLs
(which embed the token) never leave `get_all()`. `.env` and `*.db` are gitignored.

## Reading the data — important
- **Every insight is `period=lifetime`: each snapshot is a cumulative total since
  the post went up, NOT a per-day value.** Change over a period = later snapshot
  minus earlier snapshot for the same post.
- Snapshots are append-only; counters (likes etc.) move between pulls.
- Metric support depends on `media_product_type`:
  - FEED: reach, views, saved, shares, total_interactions, follows, profile_visits
  - REELS: reach, views, saved, shares, total_interactions,
    ig_reels_avg_watch_time, ig_reels_video_view_total_time, reels_skip_rate
    (Meta rejects follows/profile_visits for reels).
- A NULL metric in `snapshots` means "not applicable to this product type".
  A failed fetch writes no row; the error is in `runs.errors`.
- Units (Meta doesn't document them; inferred): watch-time columns are
  milliseconds; `reels_skip_rate_pct` is a percent (68.3 = 68.3%).
  `reels_avg_watch_time_ms` is not total ÷ views — Meta uses a different
  denominator, so keep the raw value.
- **`views = 0` means Meta has no impression data** (every 2023 FEED post, most
  of 2024's). Their reach is tiny and interactions/reach can exceed 100%.
  Exclude them from any reach-based analysis. No reel is affected.
- **Skip rate → reach, not the reverse.** Instagram uses early retention as a
  ranking input, so a low skip rate is plausibly a *cause* of distribution, not
  just correlated with it. Treat skip rate as a leading indicator worth
  optimizing directly. Evidence: Spearman ρ ≈ −0.66 for 2025–26 reels and
  ≈ −0.79 for 2026 reels. 2024 reels ran the other way (+0.76), probably
  because they were shown mostly to followers. Don't pool 2024 with later eras.
- **Reel length doesn't predict skip rate** (Spearman ρ ≈ 0 in every era,
  n=80, 2026-11-27). Most reels are under 15 s, so long reels are thin data.
- Reach and interactions are long-tailed (one reel: 275k reach). Report p90 and
  max alongside the median; the median alone hides the upside.
- History goes back to March 2023 (202 posts as of 2026-10-28; `/me/media`
  returns 25 per page, so always paginate). Older posts skew FEED; recent ones
  are mostly REELS. Posting cadence is irregular (e.g. gaps Apr–Jul and
  Aug–Sep 2026, near-daily in Oct 2026). Filter on `posts.posted_at` (UTC,
  `...Z`) to compare like periods.
