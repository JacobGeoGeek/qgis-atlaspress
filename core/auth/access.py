from collections.abc import Callable
from threading import Condition
from time import monotonic


class SessionAccess:
    """A credential source bound to one account session, including its in-flight work."""

    def __init__(self, request_refresh: Callable[[], None]) -> None:
        self._request_refresh = request_refresh
        self._condition = Condition()
        self._token: str | None = None
        self._expires = 0.0
        self._retry_at = 0.0
        self._refreshing = False
        self._closed = False

    @property
    def active(self) -> bool:
        with self._condition:
            return not self._closed

    def update(self, token: str, expires: float) -> None:
        with self._condition:
            self._token = token
            self._expires = expires
            self._retry_at = 0.0
            self._refreshing = False
            self._condition.notify_all()

    def credentials(self, is_cancelled: Callable[[], bool] | None = None) -> tuple[str | None, int]:
        """Get a token for a background request, with status 401 if closed or 0 otherwise."""
        with self._condition:
            if self._closed:
                return None, 401
            if is_cancelled is not None and is_cancelled():
                return None, 0

            now = monotonic()

            if self._expires > now:
                return self._token, 0

            if now < self._retry_at:
                return None, 0

            if not self._refreshing:
                self._refreshing = True
                self._request_refresh()

            deadline = monotonic() + 20
            while self._refreshing and (is_cancelled is None or not is_cancelled()):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                # A task can cancel without changing the shared session or waking the condition.
                self._condition.wait(remaining if is_cancelled is None else min(remaining, 0.1))

            if self._closed:
                return None, 401
            if is_cancelled is not None and is_cancelled():
                return None, 0

            return (self._token if self._expires > monotonic() else None), 0

    def rejected(self, token: str) -> None:
        with self._condition:
            if self._closed or token != self._token:
                return

            self._expires = 0.0

            if not self._refreshing and monotonic() >= self._retry_at:
                self._refreshing = True
                self._request_refresh()

    def refresh_failed(self) -> None:
        with self._condition:
            self._retry_at = monotonic() + 5
            self._refreshing = False
            self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._token = None
            self._refreshing = False
            self._condition.notify_all()
