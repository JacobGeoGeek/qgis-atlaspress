from collections.abc import Callable

from qgis.core import Qgis, QgsFeedback, QgsMessageLog, QgsTask

from ...config.model.http_response import HttpResponseError
from ..models import QuoteResponse
from ..quote_service import QuoteRequestError, QuoteService

MESSAGE_CATEGORY = "CreateQuoteTask"


class CreateQuoteTask(QgsTask):
    def __init__(
        self,
        quote_service: QuoteService,
        payload: dict[str, object],
        on_finished_callback: Callable[
            [bool, QuoteResponse | None, HttpResponseError | None], None
        ],
    ) -> None:
        super().__init__(
            "Create Atlas Press quote",
            QgsTask.CanCancel,
        )
        self._quote_service = quote_service
        self._payload = payload
        self._on_finished_callback = on_finished_callback
        self._feedback = QgsFeedback()
        self._quote: QuoteResponse | None = None
        self._error: HttpResponseError | None = None

    def cancel(self) -> None:
        self._feedback.cancel()
        super().cancel()

    def run(self) -> bool:
        if self.isCanceled():
            return False

        try:
            self._quote = self._quote_service.create_quote(self._payload, feedback=self._feedback)
            return not self.isCanceled()
        except QuoteRequestError as error:
            if self._feedback.isCanceled():
                return False
            self._error = error.error
            QgsMessageLog.logMessage(
                f"Error creating quote: {error}",
                MESSAGE_CATEGORY,
                level=Qgis.Warning,
            )
            return False
        except Exception as error:
            import traceback

            self._error = HttpResponseError(
                status_code=0,
                message=str(error) or "Could not calculate quote.",
                details=[],
            )
            QgsMessageLog.logMessage(
                f"Error creating quote: {error}\n{traceback.format_exc()}",
                MESSAGE_CATEGORY,
                level=Qgis.Critical,
            )
            return False

    def finished(self, result: bool) -> None:
        if not self.isCanceled():
            self._on_finished_callback(result, self._quote, self._error)
