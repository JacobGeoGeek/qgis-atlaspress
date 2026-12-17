from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID

from ...config.model.http_response import HttpResponseError


def _required_text(data: dict, field: str) -> str:
    value = str(data.get(field) or "").strip()
    if not value:
        raise ValueError(f"Missing checkout response field: {field}")
    return value


def _required_uuid(data: dict, field: str) -> str:
    value = _required_text(data, field)
    UUID(value)
    return value


def _optional_uuid(data: dict, field: str) -> str | None:
    value = data.get(field)
    if value is None:
        return None

    normalized_value = str(value).strip()
    UUID(normalized_value)
    return normalized_value


def _required_datetime(data: dict, field: str) -> str:
    value = _required_text(data, field)
    datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


@dataclass(frozen=True)
class CheckoutTotals:
    item_subtotal: float
    shipping: float
    tax: float
    total: float

    @classmethod
    def from_json(cls, data: dict) -> "CheckoutTotals":
        return cls(
            item_subtotal=float(data.get("itemSubtotal", 0.0)),
            shipping=float(data.get("shipping", 0.0)),
            tax=float(data.get("tax", 0.0)),
            total=float(data.get("total", 0.0)),
        )


class UnpaidQuoteStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    OPEN = "OPEN"
    PROCESSING = "PROCESSING"


class CheckoutCancellation(str, Enum):
    CANCELLED = "CANCELLED"
    PROCESSING = "PROCESSING"


@dataclass(frozen=True)
class UnpaidQuote:
    quote_id: str
    product_name: str | None
    quantity: int
    destination: str | None
    currency: str
    total: float
    expires_at: datetime
    status: UnpaidQuoteStatus
    stripe_session_id: str | None
    totals: CheckoutTotals | None = None

    @classmethod
    def from_json(cls, data: dict) -> "UnpaidQuote":
        status = UnpaidQuoteStatus(_required_text(data, "status"))
        session_id = (
            _required_text(data, "stripeSessionId") if status is UnpaidQuoteStatus.OPEN else None
        )
        expires_at = datetime.fromisoformat(
            _required_datetime(data, "expiresAt").replace("Z", "+00:00")
        )
        if expires_at.tzinfo is None:
            raise ValueError("Quote expiry must include a time zone.")

        return cls(
            quote_id=_required_uuid(data, "quoteId"),
            product_name=data.get("productName"),
            quantity=int(data["quantity"]),
            destination=data.get("destination"),
            currency=_required_text(data, "currency"),
            total=float(data["totals"]["total"]),
            expires_at=expires_at,
            status=status,
            stripe_session_id=session_id,
            totals=CheckoutTotals.from_json(data["totals"]),
        )


@dataclass(frozen=True)
class UnpaidQuoteRefresh:
    quotes: list[UnpaidQuote]
    public_order_id: str | None


@dataclass(frozen=True)
class CheckoutResponse:
    checkout_url: str
    stripe_session_id: str
    expires_at: str
    totals: CheckoutTotals

    @classmethod
    def from_json(cls, data: dict) -> "CheckoutResponse":
        totals_data = data.get("totals", {})

        return cls(
            checkout_url=_required_text(data, "checkoutUrl"),
            stripe_session_id=_required_text(data, "stripeSessionId"),
            expires_at=_required_datetime(data, "expiresAt"),
            totals=CheckoutTotals.from_json(totals_data),
        )


@dataclass(frozen=True)
class CheckoutResponseResult:
    checkout: CheckoutResponse | None
    error: HttpResponseError | None


class CheckoutStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"

    @property
    def is_final(self) -> bool:
        return self in {
            CheckoutStatus.SUCCEEDED,
            CheckoutStatus.CANCELLED,
            CheckoutStatus.FAILED,
            CheckoutStatus.EXPIRED,
        }


@dataclass(frozen=True)
class CheckoutStatusResponse:
    quote_id: str
    status: CheckoutStatus
    public_order_id: str | None
    expires_at: str

    @classmethod
    def from_json(cls, data: dict) -> "CheckoutStatusResponse":
        status = CheckoutStatus(_required_text(data, "status"))
        public_order_id = _optional_uuid(data, "publicOrderId")

        if status == CheckoutStatus.SUCCEEDED and public_order_id is None:
            raise ValueError("Successful checkout is missing its public order ID.")

        if status != CheckoutStatus.SUCCEEDED and public_order_id is not None:
            raise ValueError("Only successful checkout can include a public order ID.")

        return cls(
            quote_id=_required_uuid(data, "quoteId"),
            status=status,
            public_order_id=public_order_id,
            expires_at=_required_datetime(data, "expiresAt"),
        )


@dataclass(frozen=True)
class CheckoutStatusResponseResult:
    checkout_status: CheckoutStatusResponse | None
    error: HttpResponseError | None
