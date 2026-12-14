from math import ceil
from time import monotonic

from qgis.PyQt.QtCore import QRegularExpression, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QRegularExpressionValidator
from qgis.PyQt.QtWidgets import QDialog, QWidget

from ...core.auth.session import (
    AtlasPressSession,
    RequestCodeResult,
    RestoreResult,
    VerifyCodeResult,
)
from .sign_in_ui import Ui_SignInDialog


class SignInDialog(QDialog, Ui_SignInDialog):
    restore_incomplete = pyqtSignal()

    def __init__(self, session: AtlasPressSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        self._session = session
        self._busy = False
        self._sent_to = ""
        self._retry_after: dict[str, float] = {}
        self._cooldown = QTimer(self, singleShot=True)
        self._cooldown.timeout.connect(self._update_controls)
        self.codeEdit.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{6}")))
        self.emailEdit.textChanged.connect(self._update_controls)
        self.codeEdit.textChanged.connect(self._update_controls)
        self.sendButton.clicked.connect(self._send_code)
        self.signInButton.clicked.connect(self._verify)
        self.cancelButton.clicked.connect(self.reject)
        self._busy = True
        self._update_controls()

    def restore(self) -> None:
        self.statusLabel.setText("Restoring your AtlasPress session…")
        self._session.restore(self._restored, prompt=True)

    def _restored(self, result: RestoreResult) -> None:
        if result == "ready":
            self.accept()
            return

        self._set_busy(
            False,
            {
                "sign-in": "",
                "locked": "Unlock the QGIS Authentication Database to sign in.",
                "invalid": "Your AtlasPress session ended. Request a new code to sign in.",
                "storage-error": "QGIS could not access your saved AtlasPress session.",
                "unavailable": "Could not restore your session. Close this dialog and retry Sign In.",
            }[result],
        )
        self.restore_incomplete.emit()

    def _email(self) -> str:
        return self.emailEdit.text().strip()

    def _update_controls(self) -> None:
        email = self._email()
        valid = QRegularExpression(r"\A[^\s@]+@[^\s@]+\z").match(email).hasMatch()
        sent = bool(email and email == self._sent_to)
        remaining = self._retry_after.get(email, 0) - monotonic()
        if remaining > 0:
            self._cooldown.start(ceil(remaining * 1000))
        else:
            self._cooldown.stop()
            self._retry_after.pop(email, None)

        self.sendButton.setText("Resend Code" if sent else "Send Code")
        self.sendButton.setEnabled(valid and not self._busy and remaining <= 0)

        self.emailEdit.setEnabled(not self._busy)
        self.codeEdit.setEnabled(sent and not self._busy)
        self.signInButton.setEnabled(sent and self.codeEdit.hasAcceptableInput() and not self._busy)
        default_button = self.signInButton if sent else self.sendButton
        default_button.setDefault(True)

    def _set_busy(self, busy: bool, status: str) -> None:
        self._busy = busy
        self.statusLabel.setText(status)
        self._update_controls()

    def _send_code(self) -> None:
        email = self._email()
        self._set_busy(True, "Sending a sign-in code…")

        unlocked = self._session.unlock()

        if unlocked is None:
            return
        if not unlocked:
            self._set_busy(False, "Unlock the QGIS Authentication Database and try again.")
            return

        def code_requested(result: RequestCodeResult) -> None:
            if result in ("sent", "rate-limited"):
                self._retry_after[email] = monotonic() + 60
            if result == "sent":
                self._sent_to = email
                self.codeEdit.clear()
                self._set_busy(
                    False, "Check your email for a code. You can resend it in one minute."
                )
                self.codeEdit.setFocus()
            elif result == "rate-limited":
                self._set_busy(
                    False, "Too many code requests. Try again when the button is available."
                )
            else:
                self._set_busy(
                    False, "Could not send a code. Check your approved email and try again."
                )

        self._session.request_code(email, code_requested)

    def _verify(self) -> None:
        self._set_busy(True, "Checking your code…")
        self._session.verify_code(self._email(), self.codeEdit.text(), self._verified)

    def _verified(self, result: VerifyCodeResult, message: str) -> None:
        if result == "ready":
            self.accept()
            return

        self.codeEdit.clear()
        self._set_busy(
            False,
            message
            or {
                "storage-error": "QGIS could not save your session. Request a new code to try again.",
                "unavailable": "AtlasPress could not start a session. Request a new code and try again.",
            }.get(result, "Could not sign in. Try again."),
        )
        self.codeEdit.setFocus()

    def done(self, result: int) -> None:
        self._session.cancel()
        self._retry_after.clear()
        self._cooldown.stop()
        self.codeEdit.clear()
        self.emailEdit.clear()
        super().done(result)
