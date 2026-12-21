"""
hashtag_collect.py - snapshot public posts for a fixed list of hashtags.

Uses Instagram Graph API Hashtag Search (Facebook Login path).
Needs in .env:
    FB_ACCESS_TOKEN   long-lived user token from Facebook Login
    IG_USER_ID_FB     the 178... Instagram business account ID

Writes to tracker.db (same database as collect.py), in its own tables.
Meta limit: 30 unique hashtags per rolling 7 days. This script refuses to
query a new hashtag if that would go over the limit.

Usage:
    python hashtag_collect.py            # run all hashtags in HASHTAGS
    python hashtag_collect.py --dry-run  # show what would run, no API calls
"""

import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import requests
from dotenv import load_dotenv

# Match the version your collect.py uses.
GRAPH = "https://graph.facebook.com/v23.0"
DB_PATH = "tracker.db"
WEEKLY_LIMIT = 30

# Keep this list short and stable - every tag counts toward the 30/week cap.
HASHTAGS = [
    "houstonburgers",
    "houstonfood",
    "houstoneats",
    "bellaire",
    "burgersofinstagram",
]

MEDIA_FIELDS = "id,caption,media_type,like_count,comments_count,timestamp,permalink"


def utcnow():
    return datetime.now(timezone.utc)


def init_db(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS hashtags (
            name        TEXT PRIMARY KEY,
            hashtag_id  TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hashtag_queries (
            name        TEXT NOT NULL,
            queried_at  TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hashtag_media_snapshots (
            snapshot_at     TEXT NOT NULL,
            hashtag         TEXT NOT NULL,
            edge            TEXT NOT NULL,      -- 'top' or 'recent'
            media_id        TEXT NOT NULL,
            media_type      TEXT,
            caption         TEXT,
            like_count      INTEGER,
            comments_count  INTEGER,
            posted_at       TEXT,
            permalink       TEXT
        );
        """
    )
    conn.commit()


def tags_used_this_week(conn):
    cutoff = (utcnow() - timedelta(days=7)).isoformat()
    rows = conn.execute(
        "SELECT DISTINCT name FROM hashtag_queries WHERE queried_at >= ?", (cutoff,)
    )
    return {r[0] for r in rows}


def api_get(path, params, token):
    params = dict(params, access_token=token)
    r = requests.get(f"{GRAPH}/{path}", params=params, timeout=30)
    data = r.json()
    if "error" in data:
        # Print the error message only - never the URL, which contains the token.
        raise RuntimeError(f"{path}: {data['error'].get('message')}")
    return data


def get_hashtag_id(conn, name, ig_user, token):
    row = conn.execute("SELECT hashtag_id FROM hashtags WHERE name = ?", (name,)).fetchone()
    if row:
        return row[0]
    data = api_get("ig_hashtag_search", {"user_id": ig_user, "q": name}, token)
    hid = data["data"][0]["id"]
    conn.execute("INSERT INTO hashtags (name, hashtag_id) VALUES (?, ?)", (name, hid))
    conn.commit()
    return hid


def fetch_edge(hid, edge, ig_user, token):
    data = api_get(
        f"{hid}/{edge}_media",
        {"user_id": ig_user, "fields": MEDIA_FIELDS, "limit": 50},
        token,
    )
    return data.get("data", [])


def main():
    dry_run = "--dry-run" in sys.argv
    load_dotenv()
    token = os.getenv("FB_ACCESS_TOKEN")
    ig_user = os.getenv("IG_USER_ID_FB")
    if not token or not ig_user:
        sys.exit("Missing FB_ACCESS_TOKEN or IG_USER_ID_FB in .env")

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    used = tags_used_this_week(conn)
    new_tags = [t for t in HASHTAGS if t not in used]
    budget = WEEKLY_LIMIT - len(used)
    print(f"Unique hashtags used in last 7 days: {len(used)}/{WEEKLY_LIMIT}")

    if len(new_tags) > budget:
        sys.exit(
            f"Would add {len(new_tags)} new hashtags but only {budget} left this week. "
            "Trim HASHTAGS or wait."
        )

    if dry_run:
        print("Dry run - would query:", ", ".join(HASHTAGS))
        return

    snapshot_at = utcnow().isoformat()
    for tag in HASHTAGS:
        try:
            hid = get_hashtag_id(conn, tag, ig_user, token)
            conn.execute(
                "INSERT INTO hashtag_queries (name, queried_at) VALUES (?, ?)",
                (tag, snapshot_at),
            )
            total = 0
            for edge in ("top", "recent"):
                media = fetch_edge(hid, edge, ig_user, token)
                conn.executemany(
                    """INSERT INTO hashtag_media_snapshots
                       (snapshot_at, hashtag, edge, media_id, media_type, caption,
                        like_count, comments_count, posted_at, permalink)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [
                        (
                            snapshot_at, tag, edge, m.get("id"), m.get("media_type"),
                            m.get("caption"), m.get("like_count"),
                            m.get("comments_count"), m.get("timestamp"),
                            m.get("permalink"),
                        )
                        for m in media
                    ],
                )
                total += len(media)
            conn.commit()
            print(f"#{tag}: {total} posts saved")
        except RuntimeError as e:
            print(f"#{tag}: FAILED - {e}")

    conn.close()


if __name__ == "__main__":
    main()
