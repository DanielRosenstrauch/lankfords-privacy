"""Step 4: field discovery. Shows what /me/media and /insights return.

Run:  python3 discover.py

Only fetches the first page of media (no pagination) and makes ~3 API calls.
"""

import sys
from collections import Counter

from collect import MEDIA_FIELDS, METRICS_BY_PRODUCT_TYPE
from ig_client import ConfigError, IGApiError, IGClient


def short(text, width=40):
    text = (text or "").replace("\n", " ")
    return text if len(text) <= width else text[: width - 1] + "…"


def print_media(media):
    print(f"\n=== /me/media (first page: {len(media)} posts) ===")
    print(f"{'id':<20} {'product':<8} {'type':<15} {'timestamp':<25} {'likes':>6} {'cmts':>5}  caption")
    for m in media:
        print(
            f"{m.get('id', ''):<20} {m.get('media_product_type', '?'):<8} {m.get('media_type', '?'):<15} "
            f"{m.get('timestamp', ''):<25} {m.get('like_count', '-'):>6} {m.get('comments_count', '-'):>5}  "
            f"{short(m.get('caption'))}"
        )
    print("\nCounts by media_product_type:", dict(Counter(m.get("media_product_type") for m in media)))
    print("Fields returned on first post:", sorted(media[0].keys()) if media else "(none)")


def print_insights(client, post, metrics):
    print(f"\n=== /{post['id']}/insights ({post.get('media_product_type')}, {post.get('timestamp')}) ===")
    print(f"permalink: {post.get('permalink')}")
    try:
        body = client.get(f"{post['id']}/insights", {"metric": ",".join(metrics)})
    except IGApiError as e:
        print(f"  insights call failed: {e}")
        return
    for item in body.get("data", []):
        value = item.get("values", [{}])[0].get("value")
        print(f"  {item.get('name'):<32} {str(value):>12}   period={item.get('period')}")
        print(f"  {'':<32} {item.get('description', '')}")
    returned = {item.get("name") for item in body.get("data", [])}
    missing = [m for m in metrics if m not in returned]
    if missing:
        print(f"  requested but not returned: {missing}")


def main():
    client = IGClient()
    # client.get() strips "paging", so this is only the first page by design.
    media = client.get("me/media", {"fields": MEDIA_FIELDS}).get("data", [])
    print_media(media)

    reel = next((m for m in media if m.get("media_product_type") == "REELS"), None)
    feed = next((m for m in media if m.get("media_product_type") == "FEED"), None)

    if reel:
        print_insights(client, reel, METRICS_BY_PRODUCT_TYPE["REELS"])
    else:
        print("\nNo REELS post on the first page; skipping reel insights.")
    if feed:
        print_insights(client, feed, METRICS_BY_PRODUCT_TYPE["FEED"])
    else:
        print("\nNo FEED post on the first page; skipping feed insights.")

    print(f"\nAPI calls made: {client.calls_made}")


if __name__ == "__main__":
    try:
        main()
    except (ConfigError, IGApiError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
