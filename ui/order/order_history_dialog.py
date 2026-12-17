from datetime import datetime

from qgis.PyQt.QtCore import QEvent, QModelIndex, QObject, QSignalBlocker, Qt, pyqtSignal
from qgis.PyQt.QtGui import QPixmap, QResizeEvent
from qgis.PyQt.QtWidgets import QDialog, QLabel, QWidget

from ...core.checkout.models import UnpaidQuote, UnpaidQuoteStatus
from ...core.order.models import OrderDetail, OrderSort, OrderStatus, OrderSummary, OrderTracking
from ..common.spinner_widget import SpinnerWidget
from .order_history_dialog_ui import Ui_AtlasPressOrderHistoryDialog
from .order_item_delegate import OrderItemDelegate
from .order_list_model import OrderListModel
from .order_shipment_widget import OrderShipmentWidget
from .unpaid_quote_details import quote_expiry, quote_status, quote_status_label, quote_total


def date_text(value: datetime | None) -> str:
    return value.astimezone().strftime("%b %d, %Y %H:%M %Z") if value else "Not available"


def set_text(label: QLabel, value: str) -> None:
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(value)


class OrderHistoryDialog(QDialog, Ui_AtlasPressOrderHistoryDialog):
    order_selected = pyqtSignal(str)
    unpaid_quote_selected = pyqtSignal(object)
    activated = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setupUi(self)
        self._sign_in_instruction = self.authConfigLabel.text()
        self.statusFilterComboBox.addItem("All orders", None)
        for status in OrderStatus:
            self.statusFilterComboBox.addItem(status.value, status)
        self.sortOrderComboBox.setItemData(0, OrderSort.NEWEST)
        self.sortOrderComboBox.setItemData(1, OrderSort.OLDEST)
        self._pixmap: QPixmap | None = None
        self._tracking: OrderTracking | None = None
        self._shipment_widgets: list[OrderShipmentWidget] = []
        self.previewImageLabel.installEventFilter(self)
        self.orders_model = OrderListModel(self)
        self.ordersListView.setModel(self.orders_model)
        self._order_delegate = OrderItemDelegate(self.ordersListView)
        self.ordersListView.setItemDelegate(self._order_delegate)
        self.ordersListView.clicked.connect(self._order_activated)
        self.ordersListView.activated.connect(self._order_activated)
        self._spinners: list[SpinnerWidget] = []

        for layout in (
            self.listLoadingPageLayout,
            self.detailLoadingPageLayout,
            self.mockupLoadingPageLayout,
        ):
            spinner = SpinnerWidget(self)
            layout.insertWidget(0, spinner, alignment=Qt.AlignmentFlag.AlignCenter)
            self._spinners.append(spinner)
        self.checkoutActions.hide()
        self.checkoutNote.hide()
        self.clear_user_data()

    def _scale_preview(self):
        if self._pixmap is not None:
            self.previewImageLabel.setPixmap(
                self._pixmap.scaled(
                    self.previewImageLabel.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def _order_activated(self, index: QModelIndex) -> None:
        if self.screenStackedWidget.currentWidget() is not self.listScreenPage:
            return

        quote = index.data(OrderListModel.UnpaidQuoteRole)
        if quote is not None:
            self.unpaid_quote_selected.emit(quote)
            return

        public_id = index.data(Qt.ItemDataRole.UserRole)

        if public_id:
            self.order_selected.emit(public_id)

    def _render_tracking(self, tracking: OrderTracking | None) -> None:
        if tracking == self._tracking:
            return
        self.clear_tracking()
        self._tracking = tracking
        shipments = tracking.shipments if tracking is not None else []
        self.trackingUnavailableLabel.setVisible(not shipments)
        for number, shipment in enumerate(shipments, 1):
            widget = OrderShipmentWidget(shipment, number, self.trackingGroupBox)
            self.trackingGroupLayout.addWidget(widget)
            self._shipment_widgets.append(widget)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.WindowActivate:
            self.activated.emit()

        return super().event(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.previewImageLabel and event.type() == QEvent.Type.Resize:
            self._scale_preview()

        return super().eventFilter(watched, event)

    def clear_user_data(self, preserve_query_controls: bool = False) -> None:
        self.authConfigLabel.setText(self._sign_in_instruction)
        if not preserve_query_controls:
            self.queryControlsWidget.hide()
        self.refreshStatusLabel.clear()
        self.refreshStatusLabel.hide()
        self.orders_model.clear()
        self.orderIdLabel.setToolTip("")

        for label in (
            self.orderIdLabel,
            self.statusBadgeLabel,
            self.placedDateLabel,
            self.productDetailLabel,
            self.quantityLabel,
            self.itemSubtotalValueLabel,
            self.shippingTotalValueLabel,
            self.taxTotalValueLabel,
            self.totalValueLabel,
            self.paidAtLabel,
            self.listErrorMessageLabel,
            self.detailErrorMessageLabel,
            self.loadMoreErrorLabel,
        ):
            label.clear()

        self.clear_preview()
        self.clear_tracking()
        self.refreshOrdersButton.setText("Refresh Orders")
        self.refreshOrdersButton.setEnabled(True)
        self.loadingMoreLabel.hide()
        self.pageRetryButton.hide()
        self.screenStackedWidget.setCurrentWidget(self.listScreenPage)
        self.listStackedWidget.setCurrentWidget(self.listAuthPage)
        self.set_loading()

    def show_session_rejected(self) -> None:
        self.clear_user_data()
        self.authConfigLabel.setText(
            "My Orders could not use your current session. In Web > Atlas Press, "
            "choose Sign Out, then Sign In to try again."
        )

    def enable_unpaid_status_filters(self) -> None:
        for status in UnpaidQuoteStatus:
            self.statusFilterComboBox.addItem(quote_status_label(status), status)
        self.sortOrderLabel.setText("Sort &within groups")
        self.sortOrderComboBox.setToolTip(
            "Saved quotes appear above paid orders. Each group follows the selected sort order."
        )

    def reset_query_controls(self) -> None:
        status_blocker = QSignalBlocker(self.statusFilterComboBox)
        sort_blocker = QSignalBlocker(self.sortOrderComboBox)
        self.statusFilterComboBox.setCurrentIndex(0)
        self.sortOrderComboBox.setCurrentIndex(0)
        del status_blocker, sort_blocker

    def set_empty_message(self, filtered: bool) -> None:
        self.emptyTitleLabel.setText(
            "No orders match the selected status." if filtered else "No orders yet."
        )
        self.emptySubtitleLabel.setVisible(not filtered)

    def clear_preview(self) -> None:
        self._pixmap = None
        self.previewImageLabel.clear()
        self.previewDisclaimerLabel.hide()
        self.mockupOuterStackedWidget.setCurrentWidget(self.mockupAbsentPage)
        self.mockupOuterStackedWidget.setMaximumHeight(
            max(60, self.mockupAbsentPage.sizeHint().height())
        )

    def clear_tracking(self) -> None:
        for widget in self._shipment_widgets:
            widget.clear_tracking()
            self.trackingGroupLayout.removeWidget(widget)
            widget.deleteLater()
        self._shipment_widgets.clear()
        self._tracking = None
        self.trackingUnavailableLabel.show()

    def set_loading(
        self,
        list_loading: bool = False,
        detail_loading: bool = False,
        preview_loading: bool = False,
    ) -> None:
        for spinner, active in zip(self._spinners, (list_loading, detail_loading, preview_loading)):
            spinner.start() if active else spinner.stop()

    def set_list_loading(self, loading: bool) -> None:
        spinner = self._spinners[0]
        if loading:
            spinner.start()
        else:
            spinner.stop()

    def append_orders(self, orders: list[OrderSummary]) -> None:
        self.orders_model.append_orders(orders)

    def show_unpaid_detail(self, quote: UnpaidQuote, other_open: bool) -> None:
        self.screenStackedWidget.setCurrentWidget(self.detailScreenPage)
        self.detailStackedWidget.setCurrentWidget(self.detailContentPage)
        self.clear_preview()
        self.clear_tracking()
        self.mockupOuterStackedWidget.hide()
        self.trackingGroupBox.hide()
        self.paidAtCaption.hide()
        self.paidAtLabel.hide()

        totals = quote.totals
        product = quote.product_name or "Product details unavailable"
        if quote.destination:
            product += f"\nShips to {quote.destination}"
        values = (
            (self.orderIdLabel, f"Quote #{quote.quote_id[:8]}"),
            (self.statusBadgeLabel, quote_status(quote)),
            (self.placedDateLabel, quote_expiry(quote)),
            (self.productDetailLabel, product),
            (self.quantityLabel, f"Quantity: {quote.quantity}"),
            (
                self.itemSubtotalValueLabel,
                f"{quote.currency} {totals.item_subtotal:.2f}" if totals else "",
            ),
            (
                self.shippingTotalValueLabel,
                f"{quote.currency} {totals.shipping:.2f}" if totals else "",
            ),
            (self.taxTotalValueLabel, f"{quote.currency} {totals.tax:.2f}" if totals else ""),
            (self.totalValueLabel, quote_total(quote)),
        )
        for label, value in values:
            set_text(label, value)
        self.orderIdLabel.setToolTip(quote.quote_id)
        self.placedDateLabel.setVisible(bool(quote_expiry(quote)))
        self.itemSubtotalCaption.setVisible(totals is not None)
        self.itemSubtotalValueLabel.setVisible(totals is not None)
        self.shippingTotalCaption.setVisible(totals is not None)
        self.shippingTotalValueLabel.setVisible(totals is not None)
        show_tax = totals is not None and quote.status is not UnpaidQuoteStatus.NOT_STARTED
        self.taxTotalCaption.setVisible(show_tax)
        self.taxTotalValueLabel.setVisible(show_tax)

        is_open = quote.status is UnpaidQuoteStatus.OPEN
        can_start = quote.status is UnpaidQuoteStatus.NOT_STARTED and not other_open
        self.checkoutButton.setText("Resume checkout" if is_open else "Start checkout")
        self.checkoutButton.setVisible(is_open or can_start)
        self.cancelCheckoutButton.setVisible(is_open)
        self.checkoutActions.setVisible(is_open or can_start)

        note = ""
        if quote.status is UnpaidQuoteStatus.PROCESSING:
            note = "Payment was submitted. Refresh Details to check its status."
        elif other_open and quote.status is UnpaidQuoteStatus.NOT_STARTED:
            note = "Finish or cancel the open checkout before starting another."
        self.checkoutNote.setText(note)
        self.checkoutNote.setVisible(bool(note))
        self.refreshOrdersButton.setText("Refresh Details")

    def show_detail(self, detail: OrderDetail) -> None:
        self.checkoutActions.hide()
        self.checkoutNote.hide()
        for widget in (
            self.placedDateLabel,
            self.mockupOuterStackedWidget,
            self.trackingGroupBox,
            self.paidAtCaption,
            self.paidAtLabel,
            self.itemSubtotalCaption,
            self.itemSubtotalValueLabel,
            self.shippingTotalCaption,
            self.shippingTotalValueLabel,
            self.taxTotalCaption,
            self.taxTotalValueLabel,
        ):
            widget.show()
        order = detail.summary
        self.screenStackedWidget.setCurrentWidget(self.detailScreenPage)
        self.detailStackedWidget.setCurrentWidget(self.detailContentPage)

        values = (
            (self.orderIdLabel, f"Order #{order.public_order_id[:8]}"),
            (self.statusBadgeLabel, order.status.value),
            (self.placedDateLabel, f"Placed {date_text(order.created_at)}"),
            (
                self.productDetailLabel,
                order.product.summary if order.product else "Product details unavailable",
            ),
            (self.quantityLabel, f"Quantity: {order.quantity}"),
            (self.itemSubtotalValueLabel, f"{order.currency} {detail.item_subtotal:.2f}"),
            (self.shippingTotalValueLabel, f"{order.currency} {detail.shipping_total:.2f}"),
            (self.taxTotalValueLabel, f"{order.currency} {detail.tax_total:.2f}"),
            (self.totalValueLabel, f"{order.currency} {order.total:.2f}"),
            (self.paidAtLabel, date_text(detail.paid_at)),
        )

        for label, value in values:
            set_text(label, value)

        self.orderIdLabel.setToolTip(order.public_order_id)
        self._render_tracking(detail.tracking)

    def preview_error(self, can_refresh: bool) -> None:
        self.clear_preview()
        self.mockupOuterStackedWidget.setMaximumHeight(16777215)
        self.mockupOuterStackedWidget.setCurrentWidget(self.mockupPresentPage)
        self.mockupStackedWidget.setCurrentWidget(self.mockupErrorPage)
        self.mockupRefreshButton.setVisible(can_refresh)
        self.mockupRefreshLimitLabel.setVisible(not can_refresh)
        self.set_loading()

    def show_preview(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.previewDisclaimerLabel.show()
        self.mockupOuterStackedWidget.setMaximumHeight(16777215)
        self.mockupOuterStackedWidget.setCurrentWidget(self.mockupPresentPage)
        self.mockupStackedWidget.setCurrentWidget(self.mockupContentPage)
        self.set_loading()
        self._scale_preview()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._scale_preview()
