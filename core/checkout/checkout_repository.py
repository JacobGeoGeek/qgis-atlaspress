from typing import Final

from qgis.core import Qgis, QgsFeedback, QgsMessageLog

from ..config.http_client import HttpClient
from ..config.model.http_response import HttpResponse, HttpResponseError
from .models import (
    CheckoutCancellation,
    CheckoutResponse,
    CheckoutResponseResult,
    CheckoutStatusResponse,
    CheckoutStatusResponseResult,
    UnpaidQuote,
)


class CheckoutRepository:
    def __init__(self, http_client: HttpClient):
        self._http_client: Final[HttpClient] = http_client

    def create_checkout(
        self,
        quote_id: str,
        *,
        session_id: str | None = None,
        feedback: QgsFeedback | None = None,
    ) -> CheckoutResponseResult:
        payload = {"quoteId": quote_id}
        if session_id is not None:
            payload["stripeSessionId"] = session_id
        response: Final[HttpResponse] = self._http_client.post(
            endpoint="/functions/v1/checkout",
            payload=payload,
            feedback=feedback,
        )

        if not response.is_success():
            return CheckoutResponseResult(
                checkout=None,
                error=HttpResponseError.from_response(response),
            )

        data = response.content_json()
        if not isinstance(data, dict):
            return self._invalid_response(response)

        totals_data = data.get("totals")
        if not isinstance(totals_data, dict) or not all(
            field in totals_data for field in ("itemSubtotal", "shipping", "tax", "total")
        ):
            return self._invalid_response(response)

        try:
            checkout = CheckoutResponse.from_json(data)
        except Exception as error:
            QgsMessageLog.logMessage(
                f"Invalid checkout response: {error}", "AtlasPress", level=Qgis.Warning
            )
            return self._invalid_response(response)

        if not all(
            (
                checkout.checkout_url,
                checkout.stripe_session_id,
                checkout.expires_at,
            )
        ):
            return self._invalid_response(response)

        return CheckoutResponseResult(checkout=checkout, error=None)

    def get_checkout_status(
        self, quote_id: str, *, feedback: QgsFeedback | None = None
    ) -> CheckoutStatusResponseResult:
        response: Final[HttpResponse] = self._http_client.get(
            endpoint=f"/functions/v1/checkout/{quote_id}/status", feedback=feedback
        )

        if not response.is_success():
            return CheckoutStatusResponseResult(
                checkout_status=None,
                error=HttpResponseError.from_response(response),
            )

        data = response.content_json()
        if not isinstance(data, dict):
            return self._invalid_status_response(response)

        try:
            checkout_status = CheckoutStatusResponse.from_json(data)
        except (TypeError, ValueError):
            return self._invalid_status_response(response)

        if checkout_status.quote_id != quote_id:
            return self._invalid_status_response(response)

        return CheckoutStatusResponseResult(checkout_status=checkout_status, error=None)

    def list_unpaid_quotes(
        self, *, feedback: QgsFeedback | None = None
    ) -> tuple[list[UnpaidQuote] | None, HttpResponseError | None]:
        response = self._http_client.get(
            endpoint="/functions/v1/checkout/unpaid", feedback=feedback
        )
        if not response.is_success():
            return None, HttpResponseError.from_response(response)

        data = response.content_json()
        try:
            if not isinstance(data, dict) or not isinstance(data.get("quotes"), list):
                raise ValueError("The quotes list is missing.")
            return [UnpaidQuote.from_json(row) for row in data["quotes"]], None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None, HttpResponseError(
                response.status_code() or 0, "Unpaid quotes could not be read.", []
            )

    def cancel_checkout(
        self, quote_id: str, session_id: str, *, feedback: QgsFeedback | None = None
    ) -> tuple[CheckoutCancellation | None, HttpResponseError | None]:
        response = self._http_client.post(
            endpoint=f"/functions/v1/checkout/{quote_id}/cancel",
            payload={"stripeSessionId": session_id},
            feedback=feedback,
        )
        if not response.is_success():
            return None, HttpResponseError.from_response(response)

        data = response.content_json()
        try:
            if not isinstance(data, dict):
                raise ValueError("The cancellation payload is missing.")
            return CheckoutCancellation(data.get("status")), None
        except ValueError:
            return None, HttpResponseError(
                response.status_code() or 0, "Checkout cancellation could not be verified.", []
            )

    def _invalid_response(self, response: HttpResponse) -> CheckoutResponseResult:
        return CheckoutResponseResult(
            checkout=None,
            error=HttpResponseError(
                status_code=response.status_code() or 0,
                message="Checkout response was not valid.",
                details=[],
            ),
        )

    def _invalid_status_response(self, response: HttpResponse) -> CheckoutStatusResponseResult:
        return CheckoutStatusResponseResult(
            checkout_status=None,
            error=HttpResponseError(
                status_code=response.status_code() or 0,
                message="Checkout status response was not valid.",
                details=[],
            ),
        )
