"""A rotating OAuth credential shared by the workers of one run (gap T117 S9b; the scale plan's
S9b, infra R13).

Outreach issues a new refresh token with every access token and ends the old one, so two workers
of one ledger run that each refreshed from the same token would revoke each other. While a run's
keeper is set (using()), a connector asks it for the access token instead (current()): the keeper
hands out the run's current one, and when there is none, it ends within a minute, or it was just
refused, refreshes it while holding the credential's lock in the store, one worker at a time,
from the newest refresh token, and keeps the new pair for the others (jobs/credentials.py).
Without a keeper (a plain run, a Test Connection) a connector refreshes on its own, as before.
"""

import contextvars
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Grant:
    """What a refresh returned: the access token, its lifetime and the rotated refresh token."""

    access: str
    expires_in: float
    refresh: str | None


class Keeper(Protocol):
    def access_token(self, name: str, refresh: Callable[[str | None], Grant],
                     refused: str | None = None) -> str:
        """The run's access token for the credential name. refresh(newest refresh token, or None
        for the configured one) is called under the credential's lock when a new one is needed;
        refused: the token the provider just refused (401)."""
        ...


_active: contextvars.ContextVar[Keeper | None] = contextvars.ContextVar("tokens", default=None)


def current() -> Keeper | None:
    return _active.get()


@contextmanager
def using(keeper: Keeper | None) -> Iterator[Keeper | None]:
    token = _active.set(keeper)
    try:
        yield keeper
    finally:
        _active.reset(token)
