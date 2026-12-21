"""SQLite storage for post metadata and append-only metric snapshots.

Snapshots are never updated or deleted. Every insight is a lifetime
cumulative total, so change over time = difference between snapshots.
A NULL metric means "not applicable to this media_product_type"; a failed
fetch writes no snapshot row at all (the error goes in runs.errors).
"""

import json
import sqlite3
from datetime import datetime, timezone

from ig_client import PROJECT_DIR

DB_PATH = PROJECT_DIR / "tracker.db"
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
  media_id            TEXT PRIMARY KEY,
  media_product_type  TEXT NOT NULL,          -- FEED | REELS
  media_type          TEXT,                   -- IMAGE | VIDEO | CAROUSEL_ALBUM
  posted_at           TEXT NOT NULL,          -- UTC 'YYYY-MM-DDTHH:MM:SSZ'
  permalink           TEXT,
  caption             TEXT,                   -- latest seen
  first_seen_at       TEXT NOT NULL,
  last_seen_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  run_id        INTEGER PRIMARY KEY,
  started_at    TEXT NOT NULL,
  finished_at   TEXT,
  posts_seen    INTEGER,
  snapshots_ok  INTEGER,
  errors        TEXT,                         -- JSON list of {media_id, message}, redacted
  api_calls     INTEGER
);

CREATE TABLE IF NOT EXISTS snapshots (
  snapshot_id   INTEGER PRIMARY KEY,
  run_id        INTEGER NOT NULL REFERENCES runs(run_id),
  media_id      TEXT    NOT NULL REFERENCES posts(media_id),
  captured_at   TEXT    NOT NULL,             -- UTC, when this post's insights were fetched
  -- from /me/media (all types)
  like_count            INTEGER,
  comments_count        INTEGER,
  -- insights, all types (lifetime cumulative)
  reach                 INTEGER,
  views                 INTEGER,
  saved                 INTEGER,
  shares                INTEGER,
  total_interactions    INTEGER,
  -- FEED only
  follows               INTEGER,
  profile_visits        INTEGER,
  -- REELS only
  reels_avg_watch_time_ms    INTEGER,         -- ig_reels_avg_watch_time (ms, inferred)
  reels_total_watch_time_ms  INTEGER,         -- ig_reels_video_view_total_time (ms, inferred)
  reels_skip_rate_pct        REAL,            -- reels_skip_rate, e.g. 68.3
  UNIQUE (run_id, media_id)
);

CREATE INDEX IF NOT EXISTS idx_snapshots_media_time ON snapshots(media_id, captured_at);

-- Reel length never changes, so one row per reel (filled by durations.py).
CREATE TABLE IF NOT EXISTS reel_durations (
  media_id      TEXT PRIMARY KEY REFERENCES posts(media_id),
  duration_s    REAL NOT NULL,                -- from the MP4 header (mvhd)
  fetched_at    TEXT NOT NULL
);
"""

SNAPSHOT_METRIC_COLUMNS = (
    "like_count", "comments_count",
    "reach", "views", "saved", "shares", "total_interactions",
    "follows", "profile_visits",
    "reels_avg_watch_time_ms", "reels_total_watch_time_ms", "reels_skip_rate_pct",
)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_ig_timestamp(value):
    """'2026-10-27T20:04:00+0000' -> '2026-10-27T20:04:00Z' (SQLite-parsable)."""
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    return conn


def upsert_post(conn, media, seen_at):
    conn.execute(
        """
        INSERT INTO posts (media_id, media_product_type, media_type, posted_at,
                           permalink, caption, first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(media_id) DO UPDATE SET
          media_product_type = excluded.media_product_type,
          media_type         = excluded.media_type,
          permalink          = excluded.permalink,
          caption            = excluded.caption,
          last_seen_at       = excluded.last_seen_at
        """,
        (
            media["id"], media["media_product_type"], media.get("media_type"),
            normalize_ig_timestamp(media["timestamp"]), media.get("permalink"),
            media.get("caption"), seen_at, seen_at,
        ),
    )


def start_run(conn):
    cur = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (utc_now(),))
    conn.commit()
    return cur.lastrowid


def insert_snapshot(conn, run_id, media_id, captured_at, metrics):
    """metrics: dict of column -> value; columns not given are stored as NULL."""
    unknown = set(metrics) - set(SNAPSHOT_METRIC_COLUMNS)
    if unknown:
        raise ValueError(f"Unknown snapshot columns: {sorted(unknown)}")
    columns = ["run_id", "media_id", "captured_at", *SNAPSHOT_METRIC_COLUMNS]
    values = [run_id, media_id, captured_at, *(metrics.get(c) for c in SNAPSHOT_METRIC_COLUMNS)]
    conn.execute(
        f"INSERT INTO snapshots ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
        values,
    )


def finish_run(conn, run_id, posts_seen, snapshots_ok, errors, api_calls):
    conn.execute(
        """
        UPDATE runs SET finished_at = ?, posts_seen = ?, snapshots_ok = ?, errors = ?, api_calls = ?
        WHERE run_id = ?
        """,
        (utc_now(), posts_seen, snapshots_ok, json.dumps(errors), api_calls, run_id),
    )
    conn.commit()
