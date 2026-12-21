"""Step 3: confirm the token belongs to the account you expect.

Run:  python3 verify.py
"""

import sys

from ig_client import ConfigError, IGApiError, IGClient


def main():
    client = IGClient()
    me = client.get("me", {"fields": "id,username"})

    print(f"Connected as: @{me.get('username')} (id {me.get('id')})")
    matches = "yes" if me.get("id") == client.user_id else "NO - check IG_USER_ID in .env"
    print(f"IG_USER_ID in .env matches: {matches}")
    print(f"API calls made: {client.calls_made}")


if __name__ == "__main__":
    try:
        main()
    except (ConfigError, IGApiError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
