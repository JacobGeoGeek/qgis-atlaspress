from qgis.core import QgsFeedback

from ..config.model.http_response import HttpResponseError
from .models import QuoteResponse
from .quote_repository import QuoteRepository


class QuoteRequestError(Exception):
    def __init__(self, error: HttpResponseError):
        super().__init__(error.message)
        self.error = error


class QuoteService:
    def __init__(self, quote_repository: QuoteRepository):
        self._quote_repository = quote_repository

    def create_quote(
        self, payload: dict[str, object], *, feedback: QgsFeedback | None = None
    ) -> QuoteResponse:
        result = self._quote_repository.create_quote(payload, feedback=feedback)

        if result.error:
            raise QuoteRequestError(result.error)

        if result.quote is None:
            raise Exception("Quote response is empty.")

        return result.quote

    def update_shipping_option(
        self,
        quote_id: str,
        selected_shipping_option_id: str,
        *,
        feedback: QgsFeedback | None = None,
    ) -> QuoteResponse:
        result = self._quote_repository.update_shipping_option(
            quote_id,
            selected_shipping_option_id,
            feedback=feedback,
        )

        if result.error:
            raise QuoteRequestError(result.error)

        if result.quote is None:
            raise Exception("Quote response is empty.")

        return result.quote
