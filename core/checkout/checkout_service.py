from qgis.core import QgsFeedback

from ..config.model.http_response import HttpResponseError
from .checkout_repository import CheckoutRepository
from .models import CheckoutCancellation, CheckoutResponse, CheckoutStatusResponse, UnpaidQuote


class CheckoutRequestError(Exception):
    def __init__(self, error: HttpResponseError):
        super().__init__(error.message)
        self.error = error


class CheckoutService:
    def __init__(self, checkout_repository: CheckoutRepository):
        self._checkout_repository = checkout_repository

    def create_checkout(
        self,
        quote_id: str,
        *,
        session_id: str | None = None,
        feedback: QgsFeedback | None = None,
    ) -> CheckoutResponse:
        if session_id is None:
            result = self._checkout_repository.create_checkout(quote_id, feedback=feedback)
        else:
            result = self._checkout_repository.create_checkout(
                quote_id, session_id=session_id, feedback=feedback
            )

        if result.error:
            raise CheckoutRequestError(result.error)

        if result.checkout is None:
            raise Exception("Checkout response is empty.")

        return result.checkout

    def get_checkout_status(
        self, quote_id: str, *, feedback: QgsFeedback | None = None
    ) -> CheckoutStatusResponse:
        result = self._checkout_repository.get_checkout_status(quote_id, feedback=feedback)

        if result.error:
            raise CheckoutRequestError(result.error)

        if result.checkout_status is None:
            raise Exception("Checkout status response is empty.")

        return result.checkout_status

    def list_unpaid_quotes(self, *, feedback: QgsFeedback | None = None) -> list[UnpaidQuote]:
        quotes, error = self._checkout_repository.list_unpaid_quotes(feedback=feedback)
        if error:
            raise CheckoutRequestError(error)
        if quotes is None:
            raise ValueError("Unpaid quotes could not be read.")
        return quotes

    def cancel_checkout(
        self, quote_id: str, session_id: str, *, feedback: QgsFeedback | None = None
    ) -> CheckoutCancellation:
        status, error = self._checkout_repository.cancel_checkout(
            quote_id, session_id, feedback=feedback
        )
        if error:
            raise CheckoutRequestError(error)
        if status is None:
            raise ValueError("Checkout cancellation could not be verified.")
        return status
