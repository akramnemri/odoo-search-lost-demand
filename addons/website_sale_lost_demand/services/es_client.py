"""The module's only door to Elasticsearch: timeouts, a cached cluster status, a circuit breaker.

`elasticsearch` (pinned in the Odoo image, docker/odoo/requirements.txt) is imported only when a real client
is built, so the host tests of this file run without it (they inject a fake low-level client).

- `cluster_status()` feeds the settings page: info, license and health within the status timeout, cached for
  a few seconds. It never raises: an outage is a status, not an error.
- `guarded()` runs one call on behalf of a shopper through the circuit breaker, within the search timeout.
  Any client error becomes `EsUnavailable`, which the caller answers with Odoo's own search (Task 3.3).

Hard deadline: the client's `request_timeout` does not cover the DNS lookup. With the `elasticsearch`
container stopped, resolving its name takes ~8 s in the `odoo` container (Docker DNS times out; measured
2026-11-06). So every call runs in a small worker pool and the caller waits at most the timeout; a call
still hanging finishes in the background and its result is dropped. Operations passed to `guarded()` must
therefore only use the client they receive, never an Odoo cursor or environment (other thread).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, replace
from typing import Any, Protocol, TypeVar

from .breaker import BreakerState, CircuitBreaker
from .config import EsConfig, load_config
from .product_index import IndexStatus, read_status

_logger = logging.getLogger(__name__)
T = TypeVar("T")
ERROR_TEXT_LIMIT = 200
# One request of an administrator's job (a bulk of 500 products, creating an index): generous, not endless.
ADMIN_TIMEOUT_SECONDS = 120.0
# Calls hanging in a DNS lookup occupy a worker until it gives up; when all are busy, new calls wait in the
# queue and hit their deadline, so a dead cluster never piles up threads.
POOL_WORKERS = 4
# Shopper searches have their own workers (Task 3.3): the sync job's bulk requests (up to 120 s) and the
# settings page never make a shopper's search queue behind them. In the threaded development server all
# requests share one process; with Odoo workers (load tests) every process has its own pools.
SEARCH_POOL_WORKERS = 8


class EsUnavailable(Exception):
    """Elasticsearch cannot answer now (down, slow, refusing, or circuit open); fall back."""


class DeadlineExceeded(Exception):
    """No answer within the call's timeout, whatever the cause (DNS, connection, slow cluster)."""


@dataclass(frozen=True)
class ClusterStatus:
    reachable: bool
    version: str = ""
    license_type: str = ""
    license_status: str = ""
    health: str = ""  # green, yellow or red
    breaker: str = BreakerState.CLOSED.value
    error: str = ""  # short and safe to show to an administrator: never a password
    checked_at: float = 0.0  # time.time() of the check


class EsService(Protocol):
    """What the Odoo glue needs; tests replace it with a fake (tests/fake_es.py)."""

    config: EsConfig

    def cluster_status(self, refresh: bool = False) -> ClusterStatus: ...

    def product_index_status(self) -> IndexStatus: ...

    def admin_call(self, operation: Callable[[Any], T], timeout: float = ...) -> T: ...

    def client_errors(self) -> tuple[type[Exception], ...]: ...

    def guarded(self, operation: Callable[[Any], T], timeout: float | None = None) -> T: ...

    def guarded_suggestions(self, operation: Callable[[Any], T]) -> T: ...


def _body(response: Any) -> Mapping[str, Any]:
    # The real client returns ObjectApiResponse (its JSON in `.body`); fakes return plain dicts.
    body = getattr(response, "body", response)
    return body if isinstance(body, Mapping) else {}


def describe_error(error: Exception) -> str:
    """Class name and the start of the message. The client never puts the password in its messages."""
    text = str(error).strip()
    if len(text) > ERROR_TEXT_LIMIT:
        text = text[:ERROR_TEXT_LIMIT] + "..."
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


class EsClient:
    def __init__(
        self,
        config: EsConfig,
        client: Any = None,
        errors: tuple[type[Exception], ...] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        """`client` and `errors` are for tests; by default the real client and its error classes are used."""
        self.config = config
        self._client = client
        self._errors = errors
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._cached: tuple[float, ClusterStatus] | None = None
        self.breaker = CircuitBreaker(config.breaker_failures, config.breaker_reset_seconds, clock)
        # The search bar has its own circuit: its limit is five times shorter, and slow suggestions must never
        # switch off the shop search (Task 9.1).
        self.suggest_breaker = CircuitBreaker(config.breaker_failures, config.breaker_reset_seconds, clock)
        self._pool = ThreadPoolExecutor(max_workers=POOL_WORKERS, thread_name_prefix="lost-demand-es")
        self._search_pool = ThreadPoolExecutor(
            max_workers=SEARCH_POOL_WORKERS, thread_name_prefix="lost-demand-search"
        )

    def _within(self, seconds: float, call: Callable[[], T], pool: ThreadPoolExecutor | None = None) -> T:
        """Run `call` in a pool; raise DeadlineExceeded when it has not finished after `seconds`."""
        future = (pool or self._pool).submit(call)
        try:
            return future.result(timeout=seconds)
        except FutureTimeout:
            future.cancel()  # still queued: never runs; already running: its result is dropped
            raise DeadlineExceeded(f"no answer within {seconds:g} s") from None

    def _raw(self) -> Any:
        with self._lock:
            if self._client is None:
                from elasticsearch import Elasticsearch  # noqa: PLC0415 - see the module docstring

                self._client = Elasticsearch(
                    self.config.url,
                    basic_auth=(self.config.username, self.config.password),
                    request_timeout=self.config.status_timeout,
                    # No hidden retries: a retry doubles the wait of a shopper; callers decide what to do.
                    max_retries=0,
                    retry_on_timeout=False,
                )
            return self._client

    def _client_errors(self) -> tuple[type[Exception], ...]:
        if self._errors is None:
            # ApiError: Elasticsearch answered with an error status (401, 429, 5xx, ...).
            # TransportError: no usable answer (connection refused, DNS failure, timeout, bad JSON).
            from elasticsearch import ApiError, TransportError  # noqa: PLC0415

            self._errors = (ApiError, TransportError)
        return self._errors

    # --- settings page ---

    def cluster_status(self, refresh: bool = False) -> ClusterStatus:
        now = self._clock()
        cached = self._cached
        if not refresh and cached is not None and now - cached[0] < self.config.health_cache_seconds:
            return replace(cached[1], breaker=self.breaker.state.value)
        status = self._fetch_status()
        self._cached = (now, status)
        return status

    def _fetch_status(self) -> ClusterStatus:
        checked_at = self._wall_clock()
        breaker = self.breaker.state.value
        timeout = self.config.status_timeout

        def fetch() -> tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]:
            client = self._raw().options(request_timeout=timeout)
            return _body(client.info()), _body(client.license.get()), _body(client.cluster.health())

        try:
            # One deadline for the three requests: the settings page waits at most `status_timeout`.
            info, license_body, health = self._within(timeout, fetch)
            license_info = license_body.get("license", {})
        except (*self._client_errors(), DeadlineExceeded) as error:
            return ClusterStatus(
                reachable=False, breaker=breaker, error=describe_error(error), checked_at=checked_at
            )
        return ClusterStatus(
            reachable=True,
            version=str(info.get("version", {}).get("number", "")),
            license_type=str(license_info.get("type", "")),
            license_status=str(license_info.get("status", "")),
            health=str(health.get("status", "")),
            breaker=breaker,
            checked_at=checked_at,
        )

    # --- administrator pages and jobs (Task 3.1) ---

    def product_index_status(self) -> IndexStatus:
        """Where the product alias points and its document count, within the status timeout; never raises."""
        timeout = self.config.status_timeout
        try:
            return self._within(timeout, lambda: read_status(self._raw().options(request_timeout=timeout)))
        except (*self._client_errors(), DeadlineExceeded) as error:
            return IndexStatus(error=describe_error(error))

    def admin_client(self, timeout: float = ADMIN_TIMEOUT_SECONDS) -> Any:
        """The raw client with a long per-request timeout, outside the circuit breaker: for an administrator's
        job (index rebuild) that runs in the caller's thread, because it reads Odoo records between calls.
        Never for shopper requests. Its errors are `client_errors()`."""
        return self._raw().options(request_timeout=timeout)

    def admin_call(self, operation: Callable[[Any], T], timeout: float = ADMIN_TIMEOUT_SECONDS) -> T:
        """Run `operation(client)` within a hard deadline, outside the circuit breaker: for background jobs
        (the index sync) that must not hang on a DNS lookup. Raises one of `client_errors()` or
        DeadlineExceeded. Like `guarded()`, `operation` may only use the client it receives."""
        return self._within(timeout, lambda: operation(self.admin_client(timeout)))

    def client_errors(self) -> tuple[type[Exception], ...]:
        return self._client_errors()

    # --- shopper requests (Task 3.3: services/shop_search.py) ---

    def guarded(self, operation: Callable[[Any], T], timeout: float | None = None) -> T:
        """Run `operation(client)` through the circuit breaker; raise EsUnavailable instead of a client error.

        Every client error counts as a failure, including a 4xx: a wrong password or a broken query
        must not hammer the cluster on every shopper request either.
        """
        return self._guarded(operation, timeout or self.config.search_timeout, self.breaker)

    def guarded_suggestions(self, operation: Callable[[Any], T]) -> T:
        """`guarded()` for the search bar: its own time limit and circuit."""
        return self._guarded(operation, self.config.suggest_timeout, self.suggest_breaker)

    def _guarded(self, operation: Callable[[Any], T], seconds: float, breaker: CircuitBreaker) -> T:
        if not breaker.allow_request():
            raise EsUnavailable("circuit open: Elasticsearch failed recently")
        try:
            result = self._within(
                seconds,
                lambda: operation(self._raw().options(request_timeout=seconds)),
                pool=self._search_pool,
            )
        except (*self._client_errors(), DeadlineExceeded) as error:
            if breaker.record_failure():
                _logger.warning("Elasticsearch circuit opened: %s", describe_error(error))
            raise EsUnavailable(describe_error(error)) from error
        breaker.record_success()
        return result


_shared: EsClient | None = None
_shared_lock = threading.Lock()


def shared_service(environ: Mapping[str, str] | None = None) -> EsClient:
    """One client per Odoo process, so the status cache and the breaker are shared by every request.

    Raises config.ConfigError when the environment is incomplete.
    """
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = EsClient(load_config(os.environ if environ is None else environ))
        return _shared
