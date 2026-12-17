from dataclasses import replace
from datetime import datetime, timezone

from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import QWidget

from ...core.checkout.models import UnpaidQuote, UnpaidQuoteStatus


def quote_total(quote: UnpaidQuote) -> str:
    label = " before tax" if quote.status is UnpaidQuoteStatus.NOT_STARTED else ""
    return f"{quote.currency} {quote.total:.2f}{label}"


def quote_status_label(status: UnpaidQuoteStatus) -> str:
    return {
        UnpaidQuoteStatus.NOT_STARTED: "Checkout not started",
        UnpaidQuoteStatus.OPEN: "Awaiting payment",
        UnpaidQuoteStatus.PROCESSING: "Payment processing",
    }[status]


def quote_status(quote: UnpaidQuote) -> str:
    return quote_status_label(quote.status)


def quote_expiry(quote: UnpaidQuote) -> str:
    if quote.status is UnpaidQuoteStatus.PROCESSING:
        return ""
    return quote.expires_at.astimezone().strftime("Expires %b %d, %Y %H:%M %Z")


class UnpaidQuoteDetails(QObject):
    refresh_requested = pyqtSignal()
    quotes_changed = pyqtSignal(list)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._quotes: list[UnpaidQuote] = []
        self._expiry_timer = QTimer(self)
        self._expiry_timer.setSingleShot(True)
        self._expiry_timer.timeout.connect(self._quotes_expired)

    def clear(self) -> None:
        self.set_quotes([])

    def set_quotes(self, quotes: list[UnpaidQuote]) -> None:
        self._quotes = quotes
        self.quotes_changed.emit(quotes)
        self._expiry_timer.stop()
        expiries = [
            quote.expires_at for quote in quotes if quote.status is not UnpaidQuoteStatus.PROCESSING
        ]
        if expiries:
            milliseconds = int((min(expiries) - datetime.now(timezone.utc)).total_seconds() * 1000)
            self._expiry_timer.start(max(1000, milliseconds + 100))

    def _quotes_expired(self) -> None:
        now = datetime.now(timezone.utc)
        self.set_quotes(
            [
                quote
                for quote in self._quotes
                if quote.status is UnpaidQuoteStatus.PROCESSING or quote.expires_at > now
            ]
        )
        self.refresh_requested.emit()

    def find(self, quote_id: str) -> UnpaidQuote | None:
        return next((quote for quote in self._quotes if quote.quote_id == quote_id), None)

    def mark_processing(self, quote_id: str) -> None:
        self.set_quotes(
            [
                (
                    replace(quote, status=UnpaidQuoteStatus.PROCESSING, stripe_session_id=None)
                    if quote.quote_id == quote_id
                    else quote
                )
                for quote in self._quotes
            ]
        )

    def has_other_open(self, quote_id: str) -> bool:
        now = datetime.now(timezone.utc)
        return any(
            row.quote_id != quote_id
            and row.status is UnpaidQuoteStatus.OPEN
            and row.expires_at > now
            for row in self._quotes
        )
