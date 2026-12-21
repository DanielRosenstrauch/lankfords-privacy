"""Store each reel's length (seconds) in reel_durations.

Run:  python3 durations.py

The Graph API has no duration field, so this asks /me/media for each reel's
media_url (paginated: ~1 API call per 25 posts) and reads the length from the
MP4 header, downloading only the first (or last) 256 KB from Instagram's CDN.
CDN downloads are not Graph API calls. Reels already stored are skipped, since
length never changes. media_url is a signed CDN link: never print or store it.
"""

import struct
import sys
import urllib.request

import db
from ig_client import ConfigError, IGApiError, IGClient

CHUNK = 256 * 1024
TIMEOUT_SECONDS = 30


def mvhd_duration(data):
    """Duration in seconds from an MP4 'mvhd' box inside data, or None."""
    i = data.find(b"mvhd")
    if i < 0:
        return None
    version = data[i + 4]
    if version == 1:
        timescale, duration = struct.unpack(">IQ", data[i + 24:i + 36])
    else:
        timescale, duration = struct.unpack(">II", data[i + 16:i + 24])
    return duration / timescale if timescale else None


def fetch_bytes(url, byte_range):
    req = urllib.request.Request(url, headers={"Range": f"bytes={byte_range}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        return resp.read(CHUNK)


def reel_duration(url):
    # The header ('moov') is usually at the start; some files put it at the end.
    for byte_range in (f"0-{CHUNK - 1}", f"-{CHUNK}"):
        seconds = mvhd_duration(fetch_bytes(url, byte_range))
        if seconds:
            return seconds
    return None


def main():
    client = IGClient()
    conn = db.connect()
    have = {r[0] for r in conn.execute("SELECT media_id FROM reel_durations")}

    media = client.get_all("me/media", {"fields": "id,media_product_type,media_url"})
    todo = [m for m in media if m.get("media_product_type") == "REELS" and m["id"] not in have]
    print(f"{len(todo)} reels need a length ({len(have)} already stored)")

    stored, failed = 0, []
    for m in todo:
        url = m.get("media_url")
        if not url:
            failed.append((m["id"], "no media_url (often a copyright-muted or removed video)"))
            continue
        try:
            seconds = reel_duration(url)
        except Exception as e:  # network error text may include the signed URL
            failed.append((m["id"], f"download failed ({type(e).__name__})"))
            continue
        if seconds is None:
            failed.append((m["id"], "no length found in MP4 header"))
            continue
        conn.execute("INSERT INTO reel_durations VALUES (?, ?, ?)", (m["id"], round(seconds, 3), db.utc_now()))
        conn.commit()
        stored += 1

    conn.close()
    print(f"Stored: {stored}")
    for media_id, why in failed:
        print(f"  skipped {media_id}: {why}")
    print(f"API calls made: {client.calls_made}")


if __name__ == "__main__":
    try:
        main()
    except (ConfigError, IGApiError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
