"""Secret source port — resolves a one-shot value without tool arguments.

Why: `page_secret(action=add)` must receive a reference (env/file), never the
value itself. The adapter reads the operator-controlled source; the application
only sees bytes and immediately wraps them in a zeroizable handle.
"""

from __future__ import annotations

from typing import Protocol


class SecretSource(Protocol):
    def resolve(self, *, source: str, ref: str) -> bytes: ...
