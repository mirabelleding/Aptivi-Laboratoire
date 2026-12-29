from __future__ import annotations

import logging
import random
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

import httpx

from aptivi.core.exceptions import RateLimited

log = logging.getLogger(__name__)

def parse_proxy(proxy_str: str | None) -> dict | None:
    if proxy_str is None:
        return None

    parts = proxy_str.split(":")

    if (
        len(parts) not in (2, 4)
        or not all(parts)
        or not parts[1].isdigit()
        or not 1 <= int(parts[1]) <= 65535
        or any(character.isspace() for character in parts[0])
        or any(character in parts[0] for character in "/@?#")
    ):
        raise ValueError("Expected proxy host:port or host:port:user:pass")

    host, port = parts[:2]
    address = f"{host}:{port}"
    credentials = {}

    if len(parts) == 4:
        user, password = parts[2:]
        credentials = {"username": user, "password": password}
        address = f"{quote(user, safe='')}:{quote(password, safe='')}@{address}"

    return {
        "jobspy": address,
        "url": f"http://{address}",
        "playwright": {
            "server": f"http://{host}:{port}",
            **credentials,
        },
    }


def build_proxy_opener(proxy: dict | None):
    proxies = (
        {"http": proxy["url"], "https": proxy["url"]}
        if proxy is not None
        else {}
    )

    return build_opener(ProxyHandler(proxies))


def retry_after_seconds(value: str | None) -> float | None:
    """Parse both forms of Retry-After, without shortening a server's delay."""

    if not value:
        return None

    try:
        seconds = int(value.strip())

        return max(
            0.0,
            float(seconds),
        )

    except (ValueError, OverflowError):
        try:
            deadline = parsedate_to_datetime(value)

            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)

            return max(
                0.0,
                (deadline - datetime.now(timezone.utc)).total_seconds(),
            )

        except (ValueError, TypeError, OverflowError):
            return None


def http_failure(exc):
    response = getattr(exc, "response", None)

    if response is not None:
        return response.status_code, response.headers.get("Retry-After")
    headers = getattr(exc, "headers", None)

    return getattr(exc, "code", None), (
        headers.get("Retry-After")
        if headers
        else None
    )


class RequestBudget:
    def __init__(
        self,
        name,
        *,
        interval=1.0,
        max_retries=2,
        cooldown=60.0,
        max_wait=120.0,
        backoff=2.0,
    ):
        self.name = name
        self.interval = interval
        self.max_retries = max_retries
        self.cooldown = cooldown
        self.max_wait = max_wait

        self.backoff = backoff
        self._lock = threading.RLock()
        self._next = 0.0
        self._deferred = False

    @property
    def deferred(self):
        with self._lock:
            return self._deferred

    def defer(self):
        with self._lock:
            if not self._deferred:
                log.warning(
                    "%s: rate limited; deferring remaining requests for this run",
                    self.name,
                )
            self._deferred = True

    @contextmanager
    def slot(self):
        """Serialize provider requests and pace their starts."""
        with self._lock:
            if self._deferred:
                raise RateLimited(
                    f"{self.name}: deferred after HTTP 429",
                )
            wait = self._next - time.monotonic()

            if wait > 0:
                time.sleep(wait)
            self._next = time.monotonic() + self.interval
            yield

    def call(self, operation):
        """Retry read-only requests, including Workday's search POST."""
        with self._lock:
            for attempt in range(self.max_retries + 1):
                try:
                    with self.slot():
                        return operation()

                except RateLimited:
                    raise

                except Exception as exc:
                    status, header = http_failure(exc)
                    transient = status in (
                        408, 429, 500,
                        502, 503, 504,
                    ) or (
                        status is None and isinstance(
                            exc,
                            (
                                URLError,
                                httpx.TransportError,
                                TimeoutError,
                            ),
                        )
                    )

                    if not transient:
                        raise
                    delay = self.backoff * (2 ** attempt) + random.uniform(
                        0,
                        self.backoff,
                    )

                    if status == 429:
                        server_delay = retry_after_seconds(header)
                        delay = max(
                            delay,
                            (
                                server_delay
                                if server_delay is not None
                                else self.cooldown
                            ),
                        )

                        if (
                            attempt == self.max_retries
                            or delay > self.max_wait
                        ):
                            self.defer()
                            raise RateLimited(
                                f"{self.name}: HTTP 429; request budget exhausted",
                            ) from exc

                    elif attempt == self.max_retries:
                        raise

                    else:
                        delay = max(
                            delay,
                            retry_after_seconds(header) or 0,
                        )

                        if delay > self.max_wait:
                            raise
                    log.warning(
                        "%s: HTTP %s; retry %d/%d in %.1fs",
                        self.name,
                        status or "transport error",
                        attempt + 1,
                        self.max_retries,
                        delay,
                    )

                    self._next = max(
                        self._next,
                        time.monotonic() + delay,
                    )


_registry_lock = threading.Lock()
_budgets = {}
_settings = {}


def configure_discovery(search):
    """Start a new discovery run. Do not reset while a crawl is active."""
    with _registry_lock:
        _budgets.clear()
        _settings.clear()
        _settings.update(
            search.get("discovery", {}),
        )


def budget_for(provider):
    with _registry_lock:
        if provider not in _budgets:
            interval = (float(
                _settings.get("jobspy_interval_seconds", 5),
            )
                        if provider.startswith("jobspy:") else
                        1 / float(
                            _settings.get("requests_per_second", 1),
                        ))

            _budgets[provider] = RequestBudget(
                provider,
                interval=interval,
                max_retries=int(
                    _settings.get("max_retries", 2),
                ),
                cooldown=float(
                    _settings.get("cooldown_seconds", 60),
                ),
                max_wait=float(
                    _settings.get("max_retry_wait_seconds", 120),
                ),
            )

        return _budgets[provider]


def browser_budget(url):
    """Share cooldowns with direct discovery when the browser visits a provider."""
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "unknown").lower()

    if (
        host == "myworkdayjobs.com"
        or host.endswith(".myworkdayjobs.com")
        or host.endswith(".myworkdaysite.com")
    ):
        return budget_for("workday")
    domains = {
        "linkedin": ("linkedin.com",),
        "indeed": (
            "indeed.com",
            "indeed.ca",
            "indeed.co.uk",
            "indeed.com.au",
        ),
        "glassdoor": (
            "glassdoor.com",
            "glassdoor.ca",
            "glassdoor.co.uk",
        ),
        "zip_recruiter": ("ziprecruiter.com",),
    }

    for site, suffixes in domains.items():
        if any(
            host == domain or host.endswith("." + domain)
            for domain in suffixes
        ):
            return budget_for(f"jobspy:{site}")

    return budget_for(f"browser:{host}")
