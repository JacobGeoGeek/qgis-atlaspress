from collections.abc import Callable
from datetime import datetime, timezone

from qgis.core import QgsApplication, QgsFeedback, QgsTaskManager
from qgis.gui import QgisInterface
from qgis.PyQt.QtCore import QObject, Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QAction, QDesktopServices, QIcon, QPixmap
from qgis.PyQt.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from qgis.PyQt.QtWidgets import QMessageBox

from ..core.checkout.checkout_service import CheckoutRequestError, CheckoutService
from ..core.checkout.models import (
    CheckoutCancellation,
    CheckoutResponse,
    UnpaidQuote,
    UnpaidQuoteStatus,
)
from ..core.checkout.tasks.checkout_history_task import (
    CheckoutHistoryResult,
    CheckoutHistoryTask,
    UnpaidQuoteRefresh,
)
from ..core.config.model.http_response import HttpResponseError
from ..core.order.models import OrderPage, OrderSort
from ..core.order.order_service import OrderService
from ..core.order.tasks import GetOrderDetailTask, ListOrdersTask
from ..ui.order import OrderHistoryDialog
from ..ui.order.unpaid_quote_details import UnpaidQuoteDetails

_CHECKOUT_CONFLICTS = {
    "A checkout is already open. Resume or cancel it in My Orders.",
    "Payment was submitted. Check the quote status in My Orders.",
    "The checkout total changed. Cancel this checkout in My Orders.",
    "This checkout has changed. Refresh My Orders and try again.",
    "This checkout has closed. Refresh My Orders before continuing.",
}


class OrderHistoryController(QObject):
    def __init__(
        self,
        iface: QgisInterface,
        order_service: OrderService | None = None,
        task_manager: QgsTaskManager | None = None,
    ) -> None:
        super().__init__(iface.mainWindow())
        self._iface = iface
        self._menu_name = "Atlas Press"
        self._configured_service = order_service
        self._checkout_service: CheckoutService | None = None
        self._unpaid_details: UnpaidQuoteDetails | None = None
        self._unpaid_quote_id: str | None = None
        self._checkout_task: CheckoutHistoryTask | None = None
        self._checkout_mutation = False
        self._pending_quote_reload = False
        self._awaiting_checkout_return = False
        self._task_manager = (
            task_manager if task_manager is not None else QgsApplication.taskManager()
        )
        self._service: OrderService | None = None
        self._dialog = None
        self._generation = 0
        self._detail_generation = 0
        self._list_task = None
        self._detail_task = None
        self._reply = None
        self._cursor = None
        self._status_filter = None
        self._sort_order = OrderSort.NEWEST
        self._detail = None
        self._public_id = None
        self._auto_refreshed = False
        self._manual_refreshed = False
        self._network = QNetworkAccessManager(self)
        self._preview_timeout = QTimer(self)
        self._preview_timeout.setSingleShot(True)
        self._preview_timeout.setInterval(30000)
        self._preview_timeout.timeout.connect(self._preview_timed_out)
        self.action = QAction("My Orders", self)
        self.action.triggered.connect(self.show)
        self.action.setEnabled(self._configured_service is not None)

    def set_session(
        self, order_service: OrderService | None, checkout_service: CheckoutService | None = None
    ) -> None:
        self._configured_service = order_service
        self._checkout_service = checkout_service
        self._awaiting_checkout_return = False
        self.action.setEnabled(self._configured_service is not None)
        self._cancel_all()
        self._service = None
        if self._dialog is not None:
            self._dialog.clear_user_data()
            self._dialog.close()

    def _on_query_changed(self):
        self._status_filter = self._dialog.statusFilterComboBox.currentData()
        self._sort_order = self._dialog.sortOrderComboBox.currentData()
        self.refresh_orders()

    def _reset_filters(self):
        if self._status_filter is None and self._sort_order is OrderSort.NEWEST:
            return
        self._dialog.reset_query_controls()
        self._on_query_changed()

    def _refresh_current_view(self) -> None:
        if self._dialog.screenStackedWidget.currentWidget() is self._dialog.detailScreenPage:
            if self._unpaid_quote_id is not None:
                self._refresh_unpaid_detail()
            elif self._public_id is not None:
                self._fetch_detail(refresh=self._detail is not None)
        else:
            self.refresh_orders()

    def _activated(self) -> None:
        if self._awaiting_checkout_return:
            self._awaiting_checkout_return = False
            if self._dialog.screenStackedWidget.currentWidget() is self._dialog.listScreenPage:
                self.refresh_orders()
        if (
            self._detail_task is None
            and self._detail is not None
            and self._detail.mockup is not None
        ):
            if self._detail.mockup.expires_at <= datetime.now(timezone.utc):
                self._ensure_preview()

    def _cancel_all(self, *, preserve_mutation: bool = False) -> None:
        self._generation += 1
        self._cancel_detail()
        self._pending_quote_reload = False
        if self._checkout_task is not None and not (preserve_mutation and self._checkout_mutation):
            task = self._checkout_task
            self._checkout_task = None
            self._checkout_mutation = False
            task.cancel()
        if self._unpaid_details is not None:
            self._unpaid_details.clear()

        if self._list_task is not None:
            self._list_task.cancel()
            self._list_task = None
        self._cursor = None

    def _cancel_detail(self):
        self._detail_generation += 1

        if self._detail_task is not None:
            self._detail_task.cancel()
            self._detail_task = None

        self._cancel_image()
        self._detail = None
        self._public_id = None
        self._unpaid_quote_id = None
        if self._dialog is not None:
            self._dialog.clear_tracking()
            self._dialog.refreshStatusLabel.hide()
            self._dialog.refreshOrdersButton.setText("Refresh Orders")
            self._dialog.refreshOrdersButton.setEnabled(True)

    def _cancel_image(self):
        self._preview_timeout.stop()
        reply = self._reply
        self._reply = None

        if reply is not None:
            reply.abort()
            reply.deleteLater()

    def _closed(self):
        self._awaiting_checkout_return = False
        self._cancel_all()
        self._service = None
        self._dialog.clear_user_data()

    def _valid(self, generation, detail_generation=None):
        return (
            generation == self._generation
            and self._dialog is not None
            and self._dialog.isVisible()
            and self._service is not None
            and (detail_generation is None or detail_generation == self._detail_generation)
        )

    def _checkout_action(
        self,
        title: str,
        action: Callable[[QgsFeedback], CheckoutHistoryResult],
        succeeded: Callable[[CheckoutHistoryResult], None],
        *,
        mutation: bool = False,
    ) -> None:
        details = self._unpaid_details
        if details is None or self._checkout_task is not None:
            return

        generation = self._generation
        detail_generation = self._detail_generation
        quote_id = self._unpaid_quote_id
        self._dialog.checkoutButton.setEnabled(False)
        self._dialog.cancelCheckoutButton.setEnabled(False)
        if quote_id is not None:
            self._dialog.refreshOrdersButton.setEnabled(False)

        def finished(result: CheckoutHistoryResult | None, error: HttpResponseError | None) -> None:
            if self._checkout_task is not task:
                return

            self._checkout_task = None
            self._checkout_mutation = False
            reload_quotes = self._pending_quote_reload
            self._pending_quote_reload = False
            if not self._valid(self._generation):
                return
            self._dialog.checkoutButton.setEnabled(True)
            self._dialog.cancelCheckoutButton.setEnabled(True)
            if self._unpaid_quote_id is not None:
                self._dialog.refreshOrdersButton.setEnabled(True)
            same_view = self._valid(generation, detail_generation) and (
                self._unpaid_quote_id == quote_id
            )
            if error is not None and self._auth_error(error):
                return
            if mutation and not same_view:
                self._load_unpaid_quotes()
                return
            if error is not None:
                if same_view and self._public_id is None:
                    self._show_checkout_error(self._checkout_failure_message(error))
            elif result is not None:
                if same_view and not mutation:
                    self._dialog.refreshStatusLabel.hide()
                succeeded(result)
            if reload_quotes and self._checkout_task is None:
                self._load_unpaid_quotes()

        task = CheckoutHistoryTask(title, action, finished)
        self._checkout_task = task
        self._checkout_mutation = mutation
        self._task_manager.addTask(task)

    def _show_unpaid_quotes(self, quotes: list[UnpaidQuote]) -> None:
        dialog = self._dialog
        if dialog is None:
            return

        status = self._status_filter
        visible = (
            [quote for quote in quotes if quote.status is status]
            if isinstance(status, UnpaidQuoteStatus)
            else quotes
        )
        # The unpaid endpoint returns quotes in creation order, newest first.
        if self._sort_order is OrderSort.OLDEST:
            visible = visible[::-1]
        dialog.orders_model.set_unpaid_quotes(visible)
        self._show_list_results()
        if self._unpaid_quote_id is not None:
            quote = next((item for item in quotes if item.quote_id == self._unpaid_quote_id), None)
            if quote is not None and self._unpaid_details is not None:
                dialog.show_unpaid_detail(
                    quote, self._unpaid_details.has_other_open(quote.quote_id)
                )
            else:
                dialog.detailErrorMessageLabel.setText(
                    "This quote is no longer available. Return to My Orders to check its status."
                )
                dialog.detailStackedWidget.setCurrentWidget(dialog.detailErrorPage)

    def _show_list_results(self) -> None:
        if self._list_task is not None:
            return
        dialog = self._dialog
        if dialog.orders_model.rowCount():
            page = dialog.listContentPage
        elif dialog.listErrorMessageLabel.text():
            page = dialog.listErrorPage
        else:
            page = dialog.listEmptyPage
        dialog.listStackedWidget.setCurrentWidget(page)

    def _show_unpaid_detail(self, quote: UnpaidQuote) -> None:
        details = self._unpaid_details
        if self._service is None or details is None or details.find(quote.quote_id) != quote:
            return
        self._cancel_detail()
        self._dialog.orders_model.set_active(False)
        self._unpaid_quote_id = quote.quote_id
        self._dialog.show_unpaid_detail(quote, details.has_other_open(quote.quote_id))
        self._dialog.refreshOrdersButton.setEnabled(self._checkout_task is None)
        self._dialog.detailScrollArea.verticalScrollBar().setValue(0)

    def _selected_unpaid_quote(self) -> UnpaidQuote | None:
        if self._unpaid_details is None or self._unpaid_quote_id is None:
            return None
        return self._unpaid_details.find(self._unpaid_quote_id)

    def _show_checkout_error(self, message: str) -> None:
        if self._dialog is not None:
            label = self._dialog.refreshStatusLabel
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(message)
            label.show()

    @staticmethod
    def _checkout_failure_message(error: HttpResponseError) -> str:
        if error.status_code == 409:
            if isinstance(error.message, str) and error.message in _CHECKOUT_CONFLICTS:
                return error.message
            return "Checkout has changed. Refresh My Orders and try again."
        return "AtlasPress could not complete the checkout request. Please try again."

    def _load_unpaid_quotes(self) -> None:
        service = self._checkout_service
        details = self._unpaid_details
        if (
            service is None
            or details is None
            or (
                self._status_filter is not None
                and not isinstance(self._status_filter, UnpaidQuoteStatus)
            )
        ):
            return
        if self._checkout_task is not None:
            self._pending_quote_reload = True
            return

        def succeeded(result: CheckoutHistoryResult) -> None:
            if isinstance(result, list):
                details.set_quotes(result)

        def load(feedback: QgsFeedback) -> list[UnpaidQuote]:
            return service.list_unpaid_quotes(feedback=feedback)

        self._checkout_action(
            "Load AtlasPress unpaid quotes",
            load,
            succeeded,
        )

    def _refresh_unpaid_detail(self) -> None:
        service = self._checkout_service
        quote_id = self._unpaid_quote_id
        details = self._unpaid_details
        if service is None or quote_id is None or details is None:
            return

        generation = self._generation
        detail_generation = self._detail_generation

        def load_status(feedback: QgsFeedback) -> UnpaidQuoteRefresh:
            quotes = service.list_unpaid_quotes(feedback=feedback)
            if any(quote.quote_id == quote_id for quote in quotes):
                return UnpaidQuoteRefresh(quotes, None)
            try:
                status = service.get_checkout_status(quote_id, feedback=feedback)
            except CheckoutRequestError as error:
                if error.error.status_code in (403, 404):
                    return UnpaidQuoteRefresh(quotes, None)
                raise
            return UnpaidQuoteRefresh(quotes, status.public_order_id)

        def succeeded(result: CheckoutHistoryResult) -> None:
            if not isinstance(result, UnpaidQuoteRefresh):
                return
            public_order_id = result.public_order_id
            if public_order_id is not None and self._valid(generation, detail_generation):
                self.open_order(public_order_id)
            details.set_quotes(result.quotes)

            if public_order_id is not None and self._status_filter is None:
                task = self._list_task
                self._list_task = None
                if task is not None:
                    task.cancel()
                self._cursor = None
                self._load_page(refresh_quotes=False)

        self._checkout_action("Refresh AtlasPress quote status", load_status, succeeded)

    def _open_unpaid_checkout(self) -> None:
        quote = self._selected_unpaid_quote()
        service = self._checkout_service
        if service is None or quote is None or quote.status is UnpaidQuoteStatus.PROCESSING:
            return
        if quote.expires_at <= datetime.now(timezone.utc):
            self._load_unpaid_quotes()
            return
        if (
            quote.status is UnpaidQuoteStatus.NOT_STARTED
            and self._unpaid_details is not None
            and self._unpaid_details.has_other_open(quote.quote_id)
        ):
            self._show_checkout_error("Finish or cancel the open checkout before starting another.")
            return

        def succeeded(result: CheckoutHistoryResult) -> None:
            if not isinstance(result, CheckoutResponse):
                return
            url = QUrl(result.checkout_url)
            if not url.isValid() or url.scheme().lower() != "https" or not url.host():
                self._show_checkout_error("Checkout returned an invalid secure URL.")
                return
            if not QDesktopServices.openUrl(url):
                self._show_checkout_error("Could not open checkout in your browser.")
                return
            self._awaiting_checkout_return = True
            self.refresh_orders()

        def open_checkout(feedback: QgsFeedback) -> CheckoutResponse:
            return service.create_checkout(
                quote.quote_id, session_id=quote.stripe_session_id, feedback=feedback
            )

        self._checkout_action("Open AtlasPress checkout", open_checkout, succeeded, mutation=True)

    def _cancel_unpaid_checkout(self) -> None:
        quote = self._selected_unpaid_quote()
        service = self._checkout_service
        details = self._unpaid_details
        generation = self._generation
        detail_generation = self._detail_generation
        if (
            service is None
            or details is None
            or quote is None
            or quote.status is not UnpaidQuoteStatus.OPEN
        ):
            return
        session_id = quote.stripe_session_id
        if session_id is None:
            return
        choice = QMessageBox.question(
            self._dialog,
            "Cancel checkout?",
            "This closes the Stripe checkout. You can start checkout again while the quote is valid.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if (
            choice != QMessageBox.StandardButton.Yes
            or not self._valid(generation, detail_generation)
            or self._selected_unpaid_quote() != quote
        ):
            return

        def succeeded(result: CheckoutHistoryResult) -> None:
            if result is CheckoutCancellation.PROCESSING:
                details.mark_processing(quote.quote_id)
                self._refresh_unpaid_detail()
            elif result is CheckoutCancellation.CANCELLED:
                self._load_unpaid_quotes()

        def cancel(feedback: QgsFeedback) -> CheckoutCancellation:
            return service.cancel_checkout(quote.quote_id, session_id, feedback=feedback)

        self._checkout_action("Cancel AtlasPress checkout", cancel, succeeded, mutation=True)

    def _load_page(self, append: bool = False, *, refresh_quotes: bool = True) -> None:
        dialog = self._dialog
        dialog.queryControlsWidget.show()
        dialog.set_empty_message(self._status_filter is not None)
        generation = self._generation
        dialog.orders_model.begin_fetch()
        dialog.pageRetryButton.hide()
        if not append:
            dialog.listErrorMessageLabel.clear()
        if append or dialog.orders_model.rowCount():
            dialog.loadingMoreLabel.show()
        else:
            dialog.listStackedWidget.setCurrentWidget(dialog.listLoadingPage)
            dialog.set_list_loading(True)
        dialog.loadMoreErrorLabel.clear()

        def finished(page: OrderPage | None, error: HttpResponseError | None) -> None:
            if self._list_task is not task or not self._valid(generation):
                return
            self._list_task = None
            dialog.set_list_loading(False)
            dialog.loadingMoreLabel.hide()
            if error is not None:
                if self._auth_error(error):
                    return
                message = self._error_message(error)
                dialog.loadMoreErrorLabel.setText(message)
                dialog.pageRetryButton.show()
                if not append:
                    dialog.listErrorMessageLabel.setText(message)
                self._show_list_results()
                dialog.orders_model.finish_fetch(self._cursor is not None, failed=True)
                if not append and refresh_quotes:
                    self._load_unpaid_quotes()
                return
            if page is None:
                return
            self._cursor = page.next_cursor
            if append:
                dialog.append_orders(page.orders)
            else:
                dialog.orders_model.update_orders(page.orders, replace=True)
            self._show_list_results()
            dialog.orders_model.set_active(
                dialog.screenStackedWidget.currentWidget() is dialog.listScreenPage
            )
            dialog.orders_model.finish_fetch(self._cursor is not None)
            if not append and refresh_quotes:
                self._load_unpaid_quotes()

        task = ListOrdersTask(
            self._service,
            self._cursor if append else None,
            finished,
            status=self._status_filter,
            sort=self._sort_order,
        )
        self._list_task = task
        self._task_manager.addTask(task)

    def _fetch_detail(self, preview_only=False, refresh=False):
        if self._detail_task is not None or self._service is None:
            return

        if not refresh:
            self._cancel_image()
        generation = self._generation
        detail_generation = self._detail_generation
        dialog = self._dialog
        dialog.refreshOrdersButton.setText("Refresh Details")
        dialog.refreshOrdersButton.setEnabled(False)

        if refresh:
            dialog.refreshStatusLabel.setText("Refreshing order details...")
            dialog.refreshStatusLabel.show()
        elif preview_only:
            dialog.clear_preview()
            dialog.mockupOuterStackedWidget.setCurrentWidget(dialog.mockupPresentPage)
            dialog.mockupStackedWidget.setCurrentWidget(dialog.mockupLoadingPage)
            dialog.set_loading(preview_loading=True)
        else:
            dialog.screenStackedWidget.setCurrentWidget(dialog.detailScreenPage)
            dialog.detailStackedWidget.setCurrentWidget(dialog.detailLoadingPage)
            dialog.set_loading(detail_loading=True)

        def finished(detail, error):
            if not self._valid(generation, detail_generation):
                return

            self._detail_task = None
            dialog.refreshOrdersButton.setEnabled(True)
            if not refresh:
                dialog.set_loading()

            if error is not None:
                if self._auth_error(error):
                    return
                if refresh and error.status_code not in (403, 404):
                    dialog.refreshStatusLabel.setText(self._error_message(error, detail=True))
                    dialog.refreshStatusLabel.show()
                    return
                if preview_only and error.status_code != 404:
                    dialog.preview_error(not self._manual_refreshed)
                else:
                    self._detail = None
                    dialog.clear_preview()
                    dialog.clear_tracking()
                    dialog.refreshStatusLabel.hide()
                    dialog.detailErrorMessageLabel.setText(self._error_message(error, detail=True))
                    dialog.detailStackedWidget.setCurrentWidget(dialog.detailErrorPage)
                return

            previous = self._detail
            self._detail = detail
            dialog.refreshStatusLabel.hide()
            if self._status_filter is None or detail.summary.status is self._status_filter:
                dialog.orders_model.update_orders([detail.summary])
            else:
                dialog.orders_model.update_orders(
                    [
                        order
                        for order in dialog.orders_model.orders
                        if order.public_order_id != detail.summary.public_order_id
                    ],
                    replace=True,
                )
            scroll = dialog.detailScrollArea.verticalScrollBar()
            position = scroll.value()
            dialog.show_detail(detail)
            if refresh:
                scroll.setValue(position)
                # Refreshing order data must not bypass bounded preview retries.
                if detail.mockup is None:
                    self._cancel_image()
                    dialog.clear_preview()
                elif previous is None or previous.mockup is None:
                    self._ensure_preview()
                return
            self._ensure_preview()

        self._detail_task = GetOrderDetailTask(self._service, self._public_id, finished)
        self._task_manager.addTask(self._detail_task)

    def _ensure_preview(self):
        if self._detail is None:
            return

        preview = self._detail.mockup

        if preview is None:
            self._dialog.clear_preview()
            return
        if preview.expires_at <= datetime.now(timezone.utc):
            self._dialog.clear_preview()
            if not self._auto_refreshed:
                self._auto_refreshed = True
                self._fetch_detail(preview_only=True)
            else:
                self._dialog.preview_error(not self._manual_refreshed)
            return

        self._download_preview(preview.url)

    def _download_preview(self, url):
        self._cancel_image()
        dialog = self._dialog
        parsed = QUrl(url)

        if not parsed.isValid() or parsed.scheme() not in ("http", "https") or not parsed.host():
            dialog.preview_error(not self._manual_refreshed)
            return
        dialog.mockupOuterStackedWidget.setCurrentWidget(dialog.mockupPresentPage)
        dialog.mockupStackedWidget.setCurrentWidget(dialog.mockupLoadingPage)
        dialog.set_loading(preview_loading=True)

        request = QNetworkRequest(parsed)
        request.setAttribute(
            QNetworkRequest.Attribute.CacheLoadControlAttribute,
            QNetworkRequest.CacheLoadControl.AlwaysNetwork,
        )
        request.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute, False)

        reply = self._network.get(request)
        self._reply = reply

        generation = self._generation
        detail_generation = self._detail_generation

        def finished():
            if self._reply is not reply or not self._valid(generation, detail_generation):
                return
            self._reply = None
            self._preview_timeout.stop()
            pixmap = QPixmap()

            if reply.error() == QNetworkReply.NetworkError.NoError:
                pixmap.loadFromData(reply.readAll())

            if pixmap.isNull():
                dialog.preview_error(not self._manual_refreshed)
            else:
                dialog.show_preview(pixmap)

            reply.deleteLater()

        reply.finished.connect(finished)
        self._preview_timeout.start()

    def _preview_timed_out(self):
        self._cancel_image()
        self._dialog.preview_error(not self._manual_refreshed)

    def _auth_error(self, error):
        if error.status_code != 401:
            return False

        self._cancel_all()
        self._service = None
        self._dialog.show_session_rejected()

        return True

    def _error_message(self, error, detail=False):
        if detail and error.status_code in (403, 404):
            return "This order is unavailable."
        if error.status_code == 400:
            return "The order request could not be processed. Please refresh and try again."

        return "Order information is temporarily unavailable. Please try again."

    def install(self):
        self._iface.addPluginToWebMenu(self._menu_name, self.action)

        for menu_action in self._iface.webMenu().actions():
            menu = menu_action.menu()
            if menu is not None and self.action in menu.actions():
                menu.setTitle(self._menu_name)
                menu.setIcon(QIcon(":/plugins/atlas_press/resources/icons/atlas_press.svg"))
                menu_action.setIconVisibleInMenu(True)
                break

    def unload(self):
        self._iface.removePluginWebMenu(self._menu_name, self.action)

        if self._dialog is not None:
            self._dialog.close()
            self._dialog.deleteLater()

        self._cancel_all()
        self.action.deleteLater()
        self.deleteLater()

    def show(self) -> None:
        if self._dialog is None:
            dialog = OrderHistoryDialog(self._iface.mainWindow())
            self._dialog = dialog
            dialog.refreshOrdersButton.clicked.connect(self._refresh_current_view)
            dialog.statusFilterComboBox.currentIndexChanged.connect(self._on_query_changed)
            dialog.sortOrderComboBox.currentIndexChanged.connect(self._on_query_changed)
            dialog.resetFiltersButton.clicked.connect(self._reset_filters)
            dialog.orders_model.fetch_requested.connect(self.load_more)
            dialog.pageRetryButton.clicked.connect(self._retry_paid_page)
            dialog.listRetryButton.clicked.connect(self._retry_paid_page)
            dialog.detailRetryButton.clicked.connect(self.retry_detail)
            dialog.backButton.clicked.connect(self.back_to_orders)
            dialog.order_selected.connect(self.open_order)
            dialog.mockupRefreshButton.clicked.connect(self.refresh_preview)
            dialog.activated.connect(self._activated)
            dialog.finished.connect(self._closed)
        if self._checkout_service is not None and self._unpaid_details is None:
            self._unpaid_details = UnpaidQuoteDetails(self._dialog)
            self._dialog.enable_unpaid_status_filters()
            self._dialog.unpaid_quote_selected.connect(self._show_unpaid_detail)
            self._dialog.checkoutButton.clicked.connect(self._open_unpaid_checkout)
            self._dialog.cancelCheckoutButton.clicked.connect(self._cancel_unpaid_checkout)
            self._unpaid_details.quotes_changed.connect(self._show_unpaid_quotes)
            self._unpaid_details.refresh_requested.connect(self._load_unpaid_quotes)

        if self._dialog.isVisible():
            self._dialog.raise_()
            self._dialog.activateWindow()
            return

        self._dialog.reset_query_controls()
        self._status_filter = None
        self._sort_order = OrderSort.NEWEST
        self._dialog.show()
        self.refresh_orders()

    def refresh_orders(self) -> None:
        self._cancel_all(preserve_mutation=True)
        self._service = None

        if self._dialog is None:
            return

        self._dialog.clear_user_data(preserve_query_controls=self._configured_service is not None)

        if self._configured_service is not None and self._dialog.isVisible():
            self._service = self._configured_service
            if isinstance(self._status_filter, UnpaidQuoteStatus):
                self._dialog.queryControlsWidget.show()
                self._dialog.set_empty_message(True)
                self._dialog.listStackedWidget.setCurrentWidget(self._dialog.listEmptyPage)
                self._load_unpaid_quotes()
            else:
                self._load_page()

    def load_more(self) -> None:
        if self._service is not None and self._cursor is not None and self._list_task is None:
            self._load_page(append=True)

    def _retry_paid_page(self) -> None:
        if self._service is not None and self._list_task is None:
            self._load_page(append=self._cursor is not None)

    def open_order(self, public_order_id: str) -> None:
        if self._service is None:
            return

        self._cancel_detail()
        self._dialog.orders_model.set_active(False)
        self._public_id = public_order_id
        self._auto_refreshed = False
        self._manual_refreshed = False
        self._dialog.clear_preview()
        self._fetch_detail()

    def retry_detail(self) -> None:
        if self._unpaid_quote_id is not None:
            self._refresh_unpaid_detail()
        elif self._public_id is not None and self._detail_task is None:
            self._fetch_detail()

    def back_to_orders(self) -> None:
        self._cancel_detail()
        self._dialog.clear_preview()
        self._dialog.set_loading()
        self._dialog.screenStackedWidget.setCurrentWidget(self._dialog.listScreenPage)
        self._show_list_results()
        self._dialog.orders_model.set_active(True)

    def refresh_preview(self):
        if (
            self._detail is None
            or self._manual_refreshed
            or self._service is None
            or self._detail_task is not None
        ):
            return

        self._manual_refreshed = True
        self._fetch_detail(preview_only=True)
