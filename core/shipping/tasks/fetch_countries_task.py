from collections.abc import Callable

from qgis.core import Qgis, QgsFeedback, QgsMessageLog, QgsTask

from ..models import Country
from ..shipping_service import ShippingService

MESSAGE_CATEGORY = "FetchCountriesTask"


class FetchCountriesTask(QgsTask):
    def __init__(
        self,
        shipping_service: ShippingService,
        on_finished_callback: Callable[[bool, list[Country]], None],
    ) -> None:
        super().__init__(
            "Fetch supported shipping countries",
            QgsTask.CanCancel,
        )
        self._shipping_service = shipping_service
        self._on_finished_callback = on_finished_callback
        self._feedback = QgsFeedback()
        self._countries: list[Country] = []

    def cancel(self) -> None:
        self._feedback.cancel()
        super().cancel()

    def run(self) -> bool:
        if self.isCanceled():
            return False

        try:
            self._countries = self._shipping_service.get_countries(feedback=self._feedback)
            return not self.isCanceled()
        except Exception as e:
            if self._feedback.isCanceled():
                return False
            import traceback

            QgsMessageLog.logMessage(
                f"Error fetching supported countries: {e}\n{traceback.format_exc()}",
                MESSAGE_CATEGORY,
                level=Qgis.Critical,
            )
            return False

    def finished(self, result: bool) -> None:
        if self.isCanceled():
            self._on_finished_callback(False, [])
            return
        self._on_finished_callback(result, self._countries)
