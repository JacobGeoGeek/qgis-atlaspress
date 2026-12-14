from hashlib import sha256
from os.path import normcase
from pathlib import Path

from qgis.core import QgsApplication, QgsAuthManager, QgsSettings
from qgis.PyQt.QtCore import QUrl


class SessionStorage:
    def __init__(
        self,
        base_url: str,
        manager: QgsAuthManager | None = None,
        settings: QgsSettings | None = None,
    ) -> None:
        self._manager = manager if manager is not None else QgsApplication.authManager()
        self._settings = settings if settings is not None else QgsSettings()
        profile = Path(QgsApplication.qgisSettingsDirPath()).resolve()
        profile_id = sha256(normcase(str(profile)).encode()).hexdigest()
        origin = self._canonical_origin(base_url)
        # Legacy entries have no profile owner and may be in a shared database.
        self._key = f"atlaspress/session/v2/{profile_id}/{origin}"
        self._blocked = f"{self._key}/signed-out"

    @staticmethod
    def _canonical_origin(base_url: str) -> str:
        url = QUrl(base_url)
        default_port = {"http": 80, "https": 443}.get(url.scheme())
        if url.port() == default_port:
            url.setPort(-1)
        url.setPath("")
        return bytes(url.toEncoded()).decode("ascii")

    def has_session(self) -> bool:
        return not self._settings.value(self._blocked, False, type=bool) and (
            not self._manager.isDisabled() and self._manager.existsAuthSetting(self._key)
        )

    def unlock(self, prompt: bool) -> bool:
        if self._manager.isDisabled():
            return False
        return self._manager.masterPasswordIsSet() or (
            prompt and self._manager.setMasterPassword(True)
        )

    def load(self) -> str | None:
        if not self.has_session():
            return None
        token = self._manager.authSetting(self._key, "", True)
        return token if isinstance(token, str) and token else None

    def save(self, token: str) -> bool:
        if not self._manager.storeAuthSetting(self._key, token, True):
            return False
        self._settings.remove(self._blocked)
        self._settings.sync()
        return True

    def clear(self) -> bool:
        # Prevent restoration even if the database fails to delete the encrypted entry.
        self._settings.setValue(self._blocked, True)
        self._settings.sync()
        if self._manager.isDisabled():
            return False
        return not self._manager.existsAuthSetting(self._key) or self._manager.removeAuthSetting(
            self._key
        )
