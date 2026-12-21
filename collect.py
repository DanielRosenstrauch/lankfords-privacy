"""Step 5: take one snapshot of every post's counters and insights.

Run:  python3 collect.py

Appends to tracker.db (never overwrites). About 1 + N API calls for N posts.
All insights are lifetime cumulative totals; see CLAUDE.md.
"""

import sys

import db
from ig_client import ConfigError, IGApiError, IGClient

MEDIA_FIELDS = "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count"

COMMON_METRICS = ["reach", "views", "saved", "shares", "total_interactions"]
METRICS_BY_PRODUCT_TYPE = {
    "FEED": COMMON_METRICS + ["follows", "profile_visits"],
    "REELS": COMMON_METRICS + ["ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "reels_skip_rate"],
}

# API metric name -> snapshots column, where they differ.
METRIC_COLUMNS = {
    "ig_reels_avg_watch_time": "reels_avg_watch_time_ms",
    "ig_reels_video_view_total_time": "reels_total_watch_time_ms",
    "reels_skip_rate": "reels_skip_rate_pct",
}


def metric_value(item):
    """Lifetime media insights come back as values[0].value; tolerate total_value too."""
    if item.get("values"):
        return item["values"][0].get("value")
    return item.get("total_value", {}).get("value")


def fetch_insights(client, media_id, metrics):
    """Return {column: value}. Raises IGApiError if any requested metric is missing,
    so a snapshot is never written with a NULL that really means "fetch failed"."""
    body = client.get(f"{media_id}/insights", {"metric": ",".join(metrics)})
    values = {item.get("name"): metric_value(item) for item in body.get("data", [])}
    missing = [m for m in metrics if values.get(m) is None]
    if missing:
        raise IGApiError(f"Insights response missing metrics: {missing}")
    return {METRIC_COLUMNS.get(m, m): values[m] for m in metrics}


def main():
    client = IGClient()
    conn = db.connect()
    run_id = db.start_run(conn)
    errors, snapshots_ok, media = [], 0, []

    try:
        media = client.get_all("me/media", {"fields": MEDIA_FIELDS})
        print(f"Run {run_id}: {len(media)} posts")

        for m in media:
            media_id = m.get("id")
            product = m.get("media_product_type")
            metrics = METRICS_BY_PRODUCT_TYPE.get(product)
            if metrics is None:
                errors.append({"media_id": media_id, "message": f"Unsupported media_product_type {product!r}; skipped"})
                continue
            try:
                captured_at = db.utc_now()
                db.upsert_post(conn, m, captured_at)
                row = fetch_insights(client, media_id, metrics)
                row["like_count"] = m.get("like_count")
                row["comments_count"] = m.get("comments_count")
                db.insert_snapshot(conn, run_id, media_id, captured_at, row)
                conn.commit()
                snapshots_ok += 1
            except (IGApiError, KeyError, ValueError) as e:
                conn.rollback()
                errors.append({"media_id": media_id, "message": client.redact(e)})
    except IGApiError as e:
        errors.append({"media_id": None, "message": f"Run aborted: {e}"})
        raise
    finally:
        db.finish_run(conn, run_id, len(media), snapshots_ok, errors, client.calls_made)
        conn.close()

    print(f"Snapshots written: {snapshots_ok}")
    for err in errors:
        print(f"  error {err['media_id']}: {err['message']}")
    print(f"API calls made: {client.calls_made}")
    if errors:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (ConfigError, IGApiError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
