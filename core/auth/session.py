from collections.abc import Callable
from time import monotonic
from typing import Literal

from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtNetwork import QNetworkReply

from .access import SessionAccess
from .repository import AuthRepository
from .storage import SessionStorage

type RequestCodeResult = Literal["sent", "rate-limited", "unavailable"]
type _SessionAcceptance = Literal["ready", "unavailable", "storage-error"]
type _RefreshResult = _SessionAcceptance | Literal["invalid"]
type RestoreResult = _RefreshResult | Literal["sign-in", "locked"]
type VerifyCodeResult = _SessionAcceptance | Literal["code-error"]
type _AuthPayload = dict[str, object]

_MAX_TIMER_INTERVAL_MS = 2**31 - 1


class AtlasPressSession(QObject):
    access_changed = pyqtSignal(object)
    session_ended = pyqtSignal(str)
    _refresh_requested = pyqtSignal()

    def __init__(
        self, repository: AuthRepository, storage: SessionStorage, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.repository = repository
        self._storage = storage
        self.access: SessionAccess | None = None
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._reply: QNetworkReply | None = None
        self._pending: object | None = None
        self._logout_reply: QNetworkReply | None = None
        self._logout_pending: object | None = None
        self._refresh_timer = QTimer(self, singleShot=True)
        self._refresh_timer.timeout.connect(self._refresh_active)
        self._refresh_requested.connect(self._refresh_active, Qt.ConnectionType.QueuedConnection)

    def unlock(self) -> bool | None:
        """Return whether the database unlocked, or None if the operation was cancelled."""
        return self._unlock(prompt=True)

    def _unlock(self, prompt: bool) -> bool | None:
        marker = self._begin()
        unlocked = self._storage.unlock(prompt=prompt)
        # QGIS can run a modal event loop while unlocking. Closing the dialog,
        # signing out, or unloading the plugin can cancel this operation.
        if self._pending is not marker:
            return None

        self._pending = None
        return unlocked

    def has_saved_session(self) -> bool:
        return self._storage.has_session()

    def restore(self, callback: Callable[[RestoreResult], None], prompt: bool = False) -> None:
        if not self.has_saved_session():
            callback("sign-in")
            return

        unlocked = self._unlock(prompt)

        if unlocked is None:
            return

        if not unlocked:
            callback("locked")
            return

        token = self._storage.load()

        if not isinstance(token, str) or not token:
            callback("storage-error")
            return

        self._send_refresh(token, callback)

    def request_code(self, email: str, callback: Callable[[RequestCodeResult], None]) -> None:
        def requested(status: int, _data: _AuthPayload) -> None:
            if 200 <= status < 300:
                callback("sent")
            elif status == 429:
                callback("rate-limited")
            else:
                callback("unavailable")

        self._send(self.repository.request_code, (email,), requested)

    def verify_code(
        self, email: str, code: str, callback: Callable[[VerifyCodeResult, str], None]
    ) -> None:
        def verified(status: int, data: _AuthPayload) -> None:
            if 200 <= status < 300:
                result = self._accept(data)
                callback(result, "")
            else:
                callback("code-error", self._error(status, data))

        self._send(self.repository.verify_code, (email, code), verified)

    def _send(
        self,
        request: Callable[..., QNetworkReply],
        args: tuple[str, ...],
        callback: Callable[[int, _AuthPayload], None],
    ) -> None:
        # Auth is a single Qt-thread flow. A closed dialog cannot accept a late reply.
        marker = self._begin()

        def finished(status: int, data: _AuthPayload) -> None:
            if self._pending is not marker:
                return
            self._reply = None
            self._pending = None
            callback(status, data)

        self._reply = request(*args, finished)

    def _begin(self) -> object:
        self.cancel()
        self._pending = object()
        return self._pending

    def cancel(self) -> None:
        self._pending = None
        reply, self._reply = self._reply, None
        if reply is not None:
            reply.abort()

    def _send_refresh(self, token: str, callback: Callable[[_RefreshResult], None]) -> None:
        def refreshed(status: int, data: _AuthPayload) -> None:
            error_code = data.get("error_code")
            if 200 <= status < 300:
                callback(self._accept(data))
            elif (
                (
                    isinstance(error_code, str)
                    and error_code
                    in {
                        "refresh_token_not_found",
                        "refresh_token_already_used",
                        "session_not_found",
                        "session_expired",
                        "user_banned",
                        "user_not_found",
                    }
                )
                or (status == 400 and data.get("error") == "invalid_grant")
                or status == 401
            ):
                self._storage.clear()
                callback("invalid")
            else:
                callback("unavailable")

        self._send(self.repository.refresh, (token,), refreshed)

    def _accept(self, data: _AuthPayload) -> _SessionAcceptance:
        access = data.get("access_token")
        refresh = data.get("refresh_token")
        expires = data.get("expires_in")

        if (
            not isinstance(access, str)
            or not access
            or not isinstance(refresh, str)
            or not refresh
            or type(expires) is not int
            or expires <= 0
        ):
            return "unavailable"

        try:
            expires_at = monotonic() + expires
        except OverflowError:
            return "unavailable"
        margin = min(60, max(1, expires // 10))
        refresh_interval = min(_MAX_TIMER_INTERVAL_MS, max(1, expires - margin) * 1000)

        if not self._storage.save(refresh):
            self._storage.clear()
            return "storage-error"

        session_access = self.access
        new = session_access is None
        if session_access is None:
            session_access = SessionAccess(self._refresh_requested.emit)
            self.access = session_access

        self._access_token = access
        self._refresh_token = refresh
        session_access.update(access, expires_at)
        self._refresh_timer.start(refresh_interval)

        if new:
            self.access_changed.emit(session_access)
        return "ready"

    def _refresh_active(self) -> None:
        access, token = self.access, self._refresh_token
        if access is None or token is None or self._reply is not None:
            return

        def refreshed(result: _RefreshResult) -> None:
            if result == "ready":
                return
            if result == "unavailable":
                access.refresh_failed()
                self._refresh_timer.start(5000)
                return
            self._end()
            self.session_ended.emit(
                "Your AtlasPress session ended. Sign in again to view your orders."
                if result == "invalid"
                else "QGIS could not save your AtlasPress session. Sign in again."
            )

        self._send_refresh(token, refreshed)

    def sign_out(self) -> bool:
        self.cancel()

        token = self._access_token

        self._end()

        cleared = self._storage.clear()

        if token:
            self._cancel_logout()
            marker = object()
            self._logout_pending = marker

            def finished(_status: int, _data: _AuthPayload) -> None:
                if self._logout_pending is marker:
                    self._logout_pending = None
                    self._logout_reply = None

            reply = self.repository.sign_out(token, finished)
            if self._logout_pending is marker:
                self._logout_reply = reply

        return cleared

    def _cancel_logout(self) -> None:
        self._logout_pending = None
        reply, self._logout_reply = self._logout_reply, None
        if reply is not None:
            reply.abort()

    def _end(self) -> None:
        self._refresh_timer.stop()

        if self.access is not None:
            self.access.close()
            self.access = None
            self.access_changed.emit(None)

        self._access_token = None
        self._refresh_token = None

    def stop(self) -> None:
        self.cancel()
        self._cancel_logout()
        self._end()

    @staticmethod
    def _error(status: int, data: _AuthPayload) -> str:
        if status == 429:
            return "Please wait a minute before requesting another code."
        if data.get("error_code") == "otp_expired" or status in (400, 403, 422):
            return "That code is invalid or expired. Try again or request a new code."
        return "AtlasPress could not verify the code. Check your connection and try again."
