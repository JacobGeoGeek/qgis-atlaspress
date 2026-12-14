from collections.abc import Callable

from qgis.core import Qgis, QgsFeedback, QgsMessageLog, QgsTask

from ..asset_service import AssetService
from ..image_normalization import ImageNormalizationError
from ..models.exported_layout import ExportedLayout

MESSAGE_CATEGORY = "UploadFileTask"


class UploadFileTask(QgsTask):
    def __init__(
        self,
        asset_service: AssetService,
        exported: ExportedLayout,
        on_finished_callback: Callable[[bool, str | None, str], None],
    ) -> None:
        super().__init__(
            "Upload layout file to Atlas Press",
            QgsTask.CanCancel,
        )
        self._asset_service = asset_service
        self._exported = exported
        self._on_finished_callback = on_finished_callback
        self._feedback = QgsFeedback()
        self._asset_id: str | None = None
        self._error_message = ""

    def cancel(self) -> None:
        self._feedback.cancel()
        super().cancel()

    def run(self) -> bool:
        if self.isCanceled():
            return False

        try:
            self._asset_id = self._asset_service.upload_export(
                self._exported, feedback=self._feedback
            )
            return not self.isCanceled()
        except Exception as error:
            if self._feedback.isCanceled():
                return False
            self._error_message = (
                str(error)
                if isinstance(error, ImageNormalizationError)
                else "Could not upload the map. Please try again."
            )
            QgsMessageLog.logMessage(
                "Could not prepare or upload the layout file.",
                MESSAGE_CATEGORY,
                level=Qgis.Critical,
            )
            return False

    def finished(self, result: bool) -> None:
        if self.isCanceled():
            self._on_finished_callback(False, None, "Map upload cancelled.")
            return
        self._on_finished_callback(result, self._asset_id, self._error_message)
