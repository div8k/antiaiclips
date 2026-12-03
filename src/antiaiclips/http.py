"""HTTP client: identifying User-Agent, per-host concurrency, bounded retries with
Retry-After, an on-disk JSON cache, and a shared byte budget for every byte fetched."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import defaultdict
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

from .config import USER_AGENT, Budgets, cache_dir
from .util import atomic_write_bytes, progress


class ProviderError(Exception):
    """A provider could not be used (HTTP error, throttling, malformed body)."""

    def __init__(self, provider: str, message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class BudgetExceeded(Exception):
    pass


class ByteBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    def add(self, n: int) -> None:
        with self._lock:
            self.used += n
            if self.used > self.limit:
                raise BudgetExceeded(f"byte budget exceeded ({self.used} > {self.limit} bytes)")

    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def would_fit(self, n: int) -> bool:
        return self.used + n <= self.limit


class Http:
    def __init__(self, budgets: Budgets | None = None, offline: bool = False, cache: bool = True):
        self.budgets = budgets or Budgets()
        self.offline = offline
        self.use_cache = cache
        self.budget = ByteBudget(self.budgets.byte_budget)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._host_sems: dict[str, threading.Semaphore] = defaultdict(
            lambda: threading.Semaphore(self.budgets.per_host_concurrency))
        self._sem_lock = threading.Lock()
        self.cache_hits = 0
        self.cache_misses = 0
        self.cache_root = cache_dir() / "http"

    # -- internals -------------------------------------------------------
    def _sem(self, url: str) -> threading.Semaphore:
        host = urlparse(url).netloc
        with self._sem_lock:
            return self._host_sems[host]

    def _cache_path(self, key: str) -> Path:
        h = hashlib.sha256(key.encode()).hexdigest()
        return self.cache_root / h[:2] / f"{h}.json"

    def _request(self, method: str, url: str, provider: str, **kw) -> requests.Response:
        if self.offline:
            raise ProviderError(provider, "offline mode: no cached response for this request")
        kw.setdefault("timeout", self.budgets.http_timeout_s)
        last: Exception | None = None
        for attempt in range(self.budgets.http_retries + 1):
            try:
                with self._sem(url):
                    r = self.session.request(method, url, **kw)
            except requests.RequestException as e:
                last = ProviderError(provider, f"network error: {e.__class__.__name__}")
                time.sleep(min(8, 0.5 * 2 ** attempt))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                wait = _retry_after(r.headers.get("Retry-After"), default=min(8, 0.5 * 2 ** attempt))
                last = ProviderError(provider, f"HTTP {r.status_code}", r.status_code)
                if attempt < self.budgets.http_retries and wait <= 30:
                    progress("retry", provider=provider, status=r.status_code, wait_s=round(wait, 1))
                    time.sleep(wait)
                    continue
                raise last
            if r.status_code >= 400:
                raise ProviderError(provider, f"HTTP {r.status_code}", r.status_code)
            return r
        raise last or ProviderError(provider, "request failed")

    # -- public ----------------------------------------------------------
    def get_json(self, url: str, provider: str, params: dict | list | None = None) -> tuple[dict, bool]:
        """Returns (json, from_cache). Rejects HTML error bodies served with 200."""
        key = url + "?" + json.dumps(params or {}, sort_keys=isinstance(params, dict))
        cp = self._cache_path(key)
        if self.use_cache and cp.exists():
            try:
                rec = json.loads(cp.read_text())
                if self.offline or time.time() - rec["t"] < self.budgets.cache_ttl_s:
                    self.cache_hits += 1
                    return rec["body"], True
            except (ValueError, KeyError):
                pass
        r = self._request("GET", url, provider, params=params)
        body = r.content
        self.budget.add(len(body))
        ctype = r.headers.get("Content-Type", "")
        if "json" not in ctype and "javascript" not in ctype:
            raise ProviderError(provider, f"expected JSON, got {ctype or 'no content type'}")
        try:
            data = json.loads(body)
        except ValueError:
            raise ProviderError(provider, "malformed JSON")
        if not isinstance(data, dict):
            raise ProviderError(provider, "unexpected JSON shape")
        self.cache_misses += 1
        if self.use_cache:
            atomic_write_bytes(cp, json.dumps({"t": time.time(), "url": url, "body": data}).encode())
        return data, False

    def get_bytes(self, url: str, provider: str, max_bytes: int, expect: tuple[str, ...] = ()) -> tuple[bytes, str]:
        """Fetch a small binary (thumbnail, original photo) inside the byte budget, with
        a content cache keyed by URL. Verifies the Content-Type prefix."""
        cp = self._cache_path("bytes:" + url).with_suffix(".bin")
        meta = cp.with_suffix(".meta")
        if self.use_cache and cp.exists() and meta.exists():
            self.cache_hits += 1
            return cp.read_bytes(), meta.read_text()
        if not self.budget.would_fit(0):
            raise BudgetExceeded("byte budget exhausted")
        r = self._request("GET", url, provider, stream=True)
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if expect and not any(ctype.startswith(e) for e in expect):
            r.close()
            raise ProviderError(provider, f"unexpected content type {ctype!r} for media")
        declared = int(r.headers.get("Content-Length") or 0)
        if declared and declared > max_bytes:
            r.close()
            raise BudgetExceeded(f"file is {declared} bytes, over the per-file limit {max_bytes}")
        buf = bytearray()
        for chunk in r.iter_content(1 << 16):
            buf += chunk
            self.budget.add(len(chunk))
            if len(buf) > max_bytes:
                r.close()
                raise BudgetExceeded(f"stream exceeded per-file limit {max_bytes}")
        if declared and len(buf) != declared:
            raise ProviderError(provider, f"truncated download ({len(buf)} of {declared} bytes)")
        self.cache_misses += 1
        if self.use_cache:
            atomic_write_bytes(cp, bytes(buf))
            atomic_write_bytes(meta, ctype.encode())
        return bytes(buf), ctype

    def head(self, url: str, provider: str) -> requests.Response:
        return self._request("HEAD", url, provider, allow_redirects=True)


def _retry_after(value: str | None, default: float) -> float:
    if not value:
        return default
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except Exception:
            return default
