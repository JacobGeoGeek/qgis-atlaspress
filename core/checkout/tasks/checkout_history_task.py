from collections.abc import Callable
from dataclasses import dataclass

from qgis.core import QgsFeedback, QgsTask

from ...config.model.http_response import HttpResponseError
from ..checkout_service import CheckoutRequestError
from ..models import CheckoutCancellation, CheckoutResponse, UnpaidQuote


@dataclass(frozen=True)
class UnpaidQuoteRefresh:
    quotes: list[UnpaidQuote]
    public_order_id: str | None


CheckoutHistoryResult = (
    CheckoutResponse | UnpaidQuoteRefresh | list[UnpaidQuote] | CheckoutCancellation
)


class CheckoutHistoryTask(QgsTask):
    def __init__(
        self,
        description: str,
        action: Callable[[QgsFeedback], CheckoutHistoryResult],
        callback: Callable[[CheckoutHistoryResult | None, HttpResponseError | None], None],
    ) -> None:
        super().__init__(description, QgsTask.CanCancel)
        self._action = action
        self._callback = callback
        self._feedback = QgsFeedback()
        self._data: CheckoutHistoryResult | None = None
        self._error: HttpResponseError | None = None

    def cancel(self) -> None:
        self._feedback.cancel()
        super().cancel()

    def run(self) -> bool:
        if self.isCanceled():
            return False
        try:
            self._data = self._action(self._feedback)
            return not self.isCanceled()
        except CheckoutRequestError as error:
            self._error = error.error
        except Exception:
            self._error = HttpResponseError(0, "Could not complete the checkout request.", [])
        return False

    def finished(self, result: bool) -> None:
        if self.isCanceled():
            self._callback(None, None)
        else:
            self._callback(self._data if result else None, self._error)
