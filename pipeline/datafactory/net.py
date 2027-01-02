"""A plain, polite web client. It never pretends to be a browser.

One request at a time per run, a pause between requests to the same host, a
size limit that counts bytes as they arrive, and retries only for faults that
can pass. A refusal (401, 403) is final: the source goes back to the owner
rather than being worked around.
"""

from __future__ import annotations

import os
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from ingest import BlockedError, FetchError, is_network_error

CONTACT_ENV = "HOOPS_CONTACT"  # a web page or address the owner is happy to publish; Wikimedia asks for one
# Project URL; a personal address belongs in HOOPS_CONTACT, never committed.
DEFAULT_CONTACT = "https://hoops.dumbmodel.com"
RETRIES = 4
PAUSE_S = 1.0
SLOW_S, SLOW_PAUSE_S = 1.0, 5.0  # Wikimedia asks for a longer pause after a slow reply
MAX_WAIT_S = 120.0


def user_agent() -> str:
    contact = os.environ.get(CONTACT_ENV, "").strip()
    return f"hoops-data-factory/1.0 ({contact or DEFAULT_CONTACT}; python-urllib)"


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise FetchError(f"{req.full_url} redirects to {newurl}: only https is allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    def __init__(
        self,
        max_bytes: int,
        *,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.left = max_bytes  # what this batch may still download
        self.requests = 0
        self._open = opener or urllib.request.build_opener(_HttpsOnly).open
        self._sleep, self._clock = sleep, clock
        self._ready: dict[str, float] = {}  # when each host may be asked again

    def get(self, url: str, params: dict[str, Any] | None = None) -> bytes:
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        host = urllib.parse.urlsplit(url).netloc
        if urllib.parse.urlsplit(url).scheme != "https":
            raise FetchError(f"{url}: only https is allowed")
        request = urllib.request.Request(url, headers={"User-Agent": user_agent(), "Accept": "*/*"})
        for attempt in range(1, RETRIES + 1):
            self._sleep(max(0.0, self._ready.get(host, 0.0) - self._clock()))
            asked = self._clock()
            try:
                self.requests += 1
                with self._open(request, timeout=60) as response:
                    return self._read(response, url)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise BlockedError(f"{url}: refused with HTTP {e.code}") from e
                if e.code != 429 and e.code < 500:
                    raise FetchError(f"{url}: HTTP {e.code}") from e
                problem, wait = f"HTTP {e.code}", _retry_after(e)
            except Exception as e:
                if not (is_network_error(e) or isinstance(e, ssl.SSLError)):
                    raise
                problem, wait = f"{type(e).__name__}: {e}", None
            finally:
                done = self._clock()
                self._ready[host] = done + (SLOW_PAUSE_S if done - asked > SLOW_S else PAUSE_S)
            if attempt < RETRIES:
                backoff = 2.0**attempt * random.uniform(0.75, 1.25)
                self._sleep(min(MAX_WAIT_S, wait if wait is not None else backoff))
        raise FetchError(f"{url}: {problem} after {RETRIES} tries")

    def _read(self, response: Any, url: str) -> bytes:
        chunks: list[bytes] = []
        while chunk := response.read(1 << 16):
            self.left -= len(chunk)
            if self.left < 0:
                raise FetchError(f"{url}: this batch's download limit was reached; nothing was kept")
            chunks.append(chunk)
        data = b"".join(chunks)
        promised = response.headers.get("Content-Length")
        if promised and promised.isdigit() and int(promised) != len(data):
            raise ConnectionError(f"received {len(data)} of {promised} bytes")
        return data


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    value = (e.headers or {}).get("Retry-After", "")
    return float(value) if value.isdigit() else None
