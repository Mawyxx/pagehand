"""Transport limits — data and boundary checks for proxy/cert/auth/politeness.

One owner for the numbers in ``DOMAIN TRANSPORT.md`` §7 and ARCH-M4 §10. Checks
raise ``LIMIT_EXCEEDED`` with ``{param, min, max}`` at the service boundary
(A42); this module performs no I/O and does not read the environment.
"""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError


@dataclass(frozen=True, slots=True)
class TransportBounds:
    bypass_default: int = 20
    bypass_cap: int = 100
    proxy_retries_default: int = 2
    proxy_retries_cap: int = 5
    concurrency_default: int = 1
    concurrency_cap: int = 4
    retries_429_default: int = 3
    retries_429_cap: int = 10
    retry_after_cap_ms: int = 60_000
    retry_after_cap_max_ms: int = 300_000
    total_deadline_default_ms: int = 30_000
    total_deadline_cap_ms: int = 600_000
    min_delay_ms: int = 250
    min_delay_cap_ms: int = 60_000
    jitter_ms: int = 100
    jitter_cap_ms: int = 5_000
    secret_max_bytes: int = 65_536
    ref_max: int = 64
    host_max: int = 253
    server_max: int = 2_048
    bypass_entry_max: int = 253
    origin_max: int = 255
    cert_path_max: int = 512
    robots_paths_cap: int = 100
    robots_path_max: int = 512
    auth_origins_cap: int = 32
    counters_cap: int = 1_000

    def check_range(self, name: str, value: object, *, low: int, high: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < low or value > high:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                f"{name} out of range",
                details={"param": name, "value": value, "min": low, "max": high},
            )
        return value

    def check_bypass(self, count: object) -> int:
        return self.check_range("bypass", count, low=0, high=self.bypass_cap)

    def check_concurrency(self, value: object) -> int:
        return self.check_range("per_origin_concurrency", value, low=1, high=self.concurrency_cap)

    def check_retries(self, value: object) -> int:
        return self.check_range("max_retries_429", value, low=0, high=self.retries_429_cap)

    def check_retry_after_cap(self, value: object) -> int:
        return self.check_range(
            "retry_after_cap_ms", value, low=0, high=self.retry_after_cap_max_ms
        )

    def check_deadline(self, value: object) -> int:
        return self.check_range("total_deadline_ms", value, low=1, high=self.total_deadline_cap_ms)

    def check_delay(self, value: object) -> int:
        return self.check_range("min_delay_ms", value, low=0, high=self.min_delay_cap_ms)

    def check_jitter(self, value: object) -> int:
        return self.check_range("jitter_ms", value, low=0, high=self.jitter_cap_ms)


__all__ = ["TransportBounds"]
