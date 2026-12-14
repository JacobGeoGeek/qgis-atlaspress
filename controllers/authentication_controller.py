from collections.abc import Callable

from qgis.gui import QgisInterface
from qgis.PyQt.QtGui import QAction

from ..core.auth.access import SessionAccess
from ..core.auth.session import AtlasPressSession, RestoreResult
from ..ui.auth.sign_in_dialog import SignInDialog


class AuthenticationController:
    def __init__(
        self,
        iface: QgisInterface,
        session: AtlasPressSession | None,
        on_access_changed: Callable[[SessionAccess | None], bool],
    ) -> None:
        self._iface = iface
        self._session = session
        self._on_access_changed = on_access_changed
        self._dialog: SignInDialog | None = None
        self._checkout_was_open = False

        window = iface.mainWindow()
        self.sign_in_action = QAction("Sign In", window)
        self.sign_in_action.triggered.connect(self._show_sign_in)
        self.sign_out_action = QAction("Sign Out", window)
        self.sign_out_action.triggered.connect(self._sign_out)
        self.sign_out_action.setEnabled(False)

        if session is not None:
            session.access_changed.connect(self._access_changed)
            session.session_ended.connect(self._session_ended)

    def start(self) -> None:
        if self._session is not None:
            self.sign_in_action.setEnabled(False)
            self.sign_out_action.setEnabled(self._session.has_saved_session())
            self._session.restore(self._startup_restore_finished)

    def stop(self) -> None:
        if self._dialog is not None:
            self._dialog.reject()
        self.sign_in_action.setEnabled(False)
        self.sign_out_action.setEnabled(False)
        if self._session is not None:
            self._session.access_changed.disconnect(self._access_changed)
            self._session.session_ended.disconnect(self._session_ended)
            self._session.stop()
            self._session.deleteLater()
            self._session = None

    def _startup_restore_finished(self, _result: RestoreResult) -> None:
        self._update_actions()

    def _update_actions(self) -> None:
        session = self._session
        if session is None:
            return
        signed_in = session.access is not None
        self.sign_in_action.setEnabled(not signed_in)
        self.sign_out_action.setEnabled(signed_in or session.has_saved_session())

    def _show_sign_in(self) -> None:
        if self._session is None:
            self._iface.messageBar().pushWarning(
                "AtlasPress", "This installation is missing its public backend configuration."
            )
            return
        if self._session.access is not None:
            return
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = SignInDialog(self._session, self._iface.mainWindow())
        self._dialog = dialog
        dialog.finished.connect(self._sign_in_finished)
        dialog.restore_incomplete.connect(self._update_actions)
        dialog.show()
        dialog.restore()

    def _sign_in_finished(self, _result: int) -> None:
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            dialog.deleteLater()
        self._update_actions()

    def _sign_out(self) -> None:
        if self._dialog is not None:
            self._dialog.reject()
        session = self._session
        if session is None:
            return
        if not session.sign_out():
            self._iface.messageBar().pushWarning(
                "AtlasPress", "Signed out. QGIS could not delete the encrypted session entry."
            )
        self._update_actions()
        self._show_checkout_notice()

    def _access_changed(self, access: SessionAccess | None) -> None:
        self._checkout_was_open = self._on_access_changed(access)
        self._update_actions()

    def _session_ended(self, message: str) -> None:
        self._iface.messageBar().pushWarning("AtlasPress", message)
        self._show_checkout_notice()

    def _show_checkout_notice(self) -> None:
        if self._checkout_was_open:
            self._checkout_was_open = False
            self._iface.messageBar().pushInfo(
                "AtlasPress",
                "You can finish payment in the open Stripe tab. "
                "Sign in again to check My Orders.",
            )
