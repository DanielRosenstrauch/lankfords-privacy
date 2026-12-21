"""Instagram Graph API client (Instagram Login, graph.instagram.com).

Every script in this project talks to Instagram through this module, so the
token-safety rules live here in one place:

  * The access token is added to requests internally and is never returned,
    printed, or included in error messages.
  * Responses have their "paging" block removed before being returned,
    because Meta embeds the access token inside paging URLs.
  * Error messages surface Meta's own error text, with any secret redacted.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = "https://graph.instagram.com"
# Change here if Meta retires this version; the API error will say so.
API_VERSION = "v24.0"

PROJECT_DIR = Path(__file__).resolve().parent
ENV_PATH = PROJECT_DIR / ".env"
REQUIRED_KEYS = ("IG_ACCESS_TOKEN", "IG_USER_ID", "IG_APP_SECRET")
TIMEOUT_SECONDS = 30


class ConfigError(Exception):
    """Problem with .env (missing file or key). Never contains a value."""


class IGApiError(Exception):
    """An error returned by the Instagram API, with secrets redacted."""

    def __init__(self, message, code=None, subcode=None, error_type=None, trace_id=None):
        super().__init__(message)
        self.code = code
        self.subcode = subcode
        self.error_type = error_type
        self.trace_id = trace_id


def load_env(path=ENV_PATH):
    """Read KEY=value lines from .env into a dict. Values are never printed."""
    if not path.exists():
        raise ConfigError(f"{path.name} not found in {path.parent} (copy .env.example to .env)")

    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        values[key] = value

    for key in REQUIRED_KEYS:
        if not values.get(key):
            raise ConfigError(f"{key} is missing or empty in {path.name}")
    return values


class IGClient:
    def __init__(self, env=None):
        env = env or load_env()
        self._token = env["IG_ACCESS_TOKEN"]
        self._app_secret = env["IG_APP_SECRET"]
        self.user_id = env["IG_USER_ID"]
        self.calls_made = 0  # every HTTP request, for rate limiting

    def redact(self, text):
        """Replace any secret appearing in text with ***."""
        text = str(text)
        for secret in (self._token, self._app_secret):
            if secret:
                text = text.replace(secret, "***")
        return text

    def get(self, path, params=None):
        """One GET request. Returns parsed JSON with any "paging" key removed."""
        body = self._request(self._build_url(path, params))
        body.pop("paging", None)
        return body

    def get_all(self, path, params=None):
        """Follow pagination and return the combined "data" list only.

        Paging URLs (which contain the token) never leave this method.
        """
        items = []
        url = self._build_url(path, params)
        while url:
            body = self._request(url)
            items.extend(body.get("data", []))
            url = body.get("paging", {}).get("next")
            if url and urllib.parse.urlparse(url).hostname != "graph.instagram.com":
                raise IGApiError("Unexpected host in paging URL; stopped following pages")
        return items

    def _build_url(self, path, params):
        query = dict(params or {})
        query["access_token"] = self._token
        path = path.lstrip("/")
        return f"{BASE_URL}/{API_VERSION}/{path}?{urllib.parse.urlencode(query)}"

    def _request(self, url):
        # The URL contains the token, so errors below are raised "from None"
        # to keep urllib's exception (which holds the URL) out of tracebacks.
        self.calls_made += 1
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            status = e.code
        except urllib.error.URLError as e:
            raise IGApiError(self.redact(f"Network error: {e.reason}")) from None
        except TimeoutError:
            raise IGApiError(f"Request timed out after {TIMEOUT_SECONDS}s") from None
        raise self._parse_error(status, raw) from None

    def _parse_error(self, status, raw):
        try:
            err = json.loads(raw).get("error", {})
        except (json.JSONDecodeError, AttributeError):
            return IGApiError(self.redact(f"HTTP {status}: non-JSON error response"))

        message = err.get("error_user_msg") or err.get("message") or "Unknown error"
        code, subcode = err.get("code"), err.get("error_subcode")
        error_type, trace_id = err.get("type"), err.get("fbtrace_id")

        text = f"Meta API error {code}"
        if subcode:
            text += f"/{subcode}"
        if error_type:
            text += f" ({error_type})"
        text += f" [HTTP {status}]: {message}"
        if trace_id:
            text += f" (fbtrace_id {trace_id})"
        return IGApiError(self.redact(text), code, subcode, error_type, trace_id)
