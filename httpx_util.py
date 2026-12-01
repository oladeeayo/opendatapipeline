"""HTTP helpers shared by all provider clients."""
import gzip
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

_last_call: dict[str, float] = {}

# Statuses worth another attempt: rate limits and server-side hiccups.
# Every other 4xx is PERMANENT (400 = wrong slug, 401/403 = auth or edge
# gate, 404 = page gone). Retrying those burned minutes of the daily run's
# budget without ever succeeding, and hid the real error behind
# "GET failed after 3 tries".
RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in RETRY_STATUS
    return True  # timeouts, resets, truncated gzip bodies


def get(url: str, *, binary: bool = False, timeout: int = 30, retries: int = 3,
        backoff: float = 2.0) -> bytes | str:
    """GET with polite retry/backoff; returns text or raw bytes."""
    host = urllib.parse.urlparse(url).netloc
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            # simple per-host 1.2s spacing to stay polite
            last = _last_call.get(host, 0.0)
            wait = 1.2 - (time.time() - last)
            if wait > 0:
                time.sleep(wait)
            _last_call[host] = time.time()

            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept-Encoding": "gzip",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or data[:2] == b"\x1f\x8b":
                    data = gzip.GzipFile(fileobj=io.BytesIO(data)).read()
                return data if binary else data.decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001 - log and retry
            last_exc = e
            if not _retryable(e) or attempt == retries:
                break
            delay = backoff * attempt
            if isinstance(e, urllib.error.HTTPError):
                try:
                    delay = max(delay, float(e.headers.get("Retry-After") or 0))
                except (AttributeError, TypeError, ValueError):
                    pass
            time.sleep(delay)
    raise RuntimeError(f"GET failed: {url} ({last_exc})") from last_exc


def get_json(url: str, **kw) -> dict:
    return json.loads(get(url, **kw))
