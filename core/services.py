from dataclasses import dataclass

from qgis.PyQt.QtCore import QObject

from .assets.asset_repository import AssetRepository
from .assets.asset_service import AssetService
from .auth.access import SessionAccess
from .auth.repository import AuthRepository
from .auth.session import AtlasPressSession
from .auth.storage import SessionStorage
from .checkout.checkout_repository import CheckoutRepository
from .checkout.checkout_service import CheckoutService
from .config.config import BackendConfig
from .config.http_client import HttpClient
from .mockup.mockup_repository import MockupRepository
from .mockup.mockup_service import MockupService
from .order.order_repository import OrderRepository
from .order.order_service import OrderService
from .product.product_repository import ProductRepository
from .product.product_service import ProductService
from .quote.quote_repository import QuoteRepository
from .quote.quote_service import QuoteService
from .shipping.shipping_repository import ShippingRepository
from .shipping.shipping_service import ShippingService


@dataclass(frozen=True)
class CoreServices:
    http_client: HttpClient
    order_service: OrderService
    checkout_service: CheckoutService
    product_service: ProductService
    asset_service: AssetService
    shipping_service: ShippingService
    quote_service: QuoteService
    mockup_service: MockupService


def create_atlaspress_session(
    config: BackendConfig, parent: QObject | None = None
) -> AtlasPressSession:
    return AtlasPressSession(
        AuthRepository(config.base_url, config.publishable_key),
        SessionStorage(config.base_url),
        parent,
    )


def create_core_services(base_url: str, access: SessionAccess) -> CoreServices:
    http_client = HttpClient(base_url, access)

    return CoreServices(
        http_client=http_client,
        order_service=OrderService(OrderRepository(http_client)),
        checkout_service=CheckoutService(CheckoutRepository(http_client)),
        product_service=ProductService(ProductRepository(http_client)),
        asset_service=AssetService(AssetRepository(http_client)),
        shipping_service=ShippingService(ShippingRepository(http_client)),
        quote_service=QuoteService(QuoteRepository(http_client)),
        mockup_service=MockupService(MockupRepository(http_client)),
    )
