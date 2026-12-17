"""Run with QGIS Python and QT_QPA_PLATFORM=offscreen; no live credentials required."""

import importlib
import sys
import types
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from qgis.PyQt.QtCore import (
    QBuffer,
    QByteArray,
    QEvent,
    QIODevice,
    QObject,
    QRect,
    Qt,
    QTimer,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPixmap
from qgis.PyQt.QtNetwork import QNetworkReply
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QMainWindow, QMenu, QStyleOptionViewItem

# Exercise relative plugin imports without requiring installation in the QGIS profile.
package = types.ModuleType("atlaspress_test")
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules.setdefault("atlaspress_test", package)
importlib.import_module("atlaspress_test.resources")
controller_module = importlib.import_module("atlaspress_test.controllers.order_history_controller")
checkout_service_module = importlib.import_module("atlaspress_test.core.checkout.checkout_service")
models = importlib.import_module("atlaspress_test.core.order.models")
repository_module = importlib.import_module("atlaspress_test.core.order.order_repository")
http_module = importlib.import_module("atlaspress_test.core.config.http_client")
error_module = importlib.import_module("atlaspress_test.core.config.model.http_response")
access_module = importlib.import_module("atlaspress_test.core.auth.access")

APP = QApplication.instance() or QApplication([])


def signed_in_client(token):
    access = access_module.SessionAccess(Mock())
    access.update(token, monotonic() + 600)
    return http_module.HttpClient("http://localhost", access)


def order_json(number=1, **changes):
    data = {
        "publicOrderId": f"00000000-0000-4000-8000-{number:012d}",
        "createdAt": "2026-11-01T10:00:00.123456+00:00",
        "updatedAt": "2026-11-01T11:00:00Z",
        "status": "PAID",
        "product": {"name": "Poster", "type": "poster", "widthIn": 24, "heightIn": 18},
        "quantity": 1,
        "total": 58,
        "currency": "USD",
        "paidAt": None,
        "itemSubtotal": 50,
        "shippingTotal": 5,
        "taxTotal": 3,
        "tracking": None,
        "mockup": None,
    }
    data.update(changes)
    return data


def preview(expired=False):
    delta = timedelta(hours=-1 if expired else 1)
    return {
        "previewUrl": "https://storage.test/preview?token=temporary",
        "previewExpiresAt": (datetime.now(timezone.utc) + delta).isoformat(),
    }


def error(status):
    return error_module.HttpResponseError(status, "SENSITIVE_SERVER_DIAGNOSTICS", [])


class TaskManager:
    def __init__(self):
        self.tasks = []

    def addTask(self, task):
        self.tasks.append(task)

    def finish(self, data=None, failure=None):
        self.tasks[-1]._callback(data, failure)


class ImageReply(QObject):
    finished = pyqtSignal()

    def __init__(self, content=b"", failed=False):
        super().__init__()
        self.content = content
        self.failed = failed
        self.aborted = False

    def error(self):
        return (
            QNetworkReply.NetworkError.UnknownNetworkError
            if self.failed
            else QNetworkReply.NetworkError.NoError
        )

    def readAll(self):
        return QByteArray(self.content)

    def abort(self):
        self.aborted = True
        self.finished.emit()


class ApiTests(unittest.TestCase):
    def test_submitted_status_uses_provider_neutral_label(self):
        detail = models.OrderDetail.from_json(order_json(status="SUBMITTED_TO_PRINTFUL"))
        self.assertEqual(detail.summary.status.value, "Submitted for fulfillment")

    def test_nullable_fields_dates_saved_money_and_statuses(self):
        for status in models.OrderStatus:
            detail = models.OrderDetail.from_json(order_json(status=status.name, product=None))
            self.assertEqual(detail.summary.status, status)
            self.assertIsNone(detail.summary.product)
            self.assertIsNone(detail.mockup)
            self.assertIsNone(detail.paid_at)
            self.assertEqual(detail.summary.total, Decimal("58"))
            self.assertEqual(detail.summary.created_at.microsecond, 123456)
        self.assertEqual(models.money(0.29), Decimal("0.29"))

    def test_opaque_cursor_encoding_preserves_exact_value(self):
        client = Mock()
        client.get.return_value.content_json.return_value = {"orders": [], "nextCursor": None}
        repo = repository_module.OrderRepository(client)
        cursor = "v1:+/%= &?unicode-\u00e9"
        result = repo.list_orders(cursor)
        self.assertIsNone(result.error)
        endpoint = client.get.call_args.kwargs["endpoint"]
        self.assertEqual(
            parse_qs(urlsplit(endpoint).query),
            {
                "limit": ["20"],
                "sort": ["newest"],
                "cursor": [cursor],
            },
        )
        encoded_url = bytes(signed_in_client("user")._build_url(endpoint).toEncoded()).decode()
        self.assertEqual(parse_qs(urlsplit(encoded_url).query)["cursor"], [cursor])
        repo.list_orders()
        client.get.assert_called_with(endpoint="/functions/v1/orders?limit=20&sort=newest")

    def test_filter_sort_and_cursor_are_encoded_for_every_combination(self):
        client = Mock()
        client.get.return_value.content_json.return_value = {"orders": [], "nextCursor": None}
        repo = repository_module.OrderRepository(client)
        cursor = "opaque:/+? &%="
        for status in (None, *models.OrderStatus):
            for sort in models.OrderSort:
                with self.subTest(status=status, sort=sort):
                    for next_cursor in (None, cursor):
                        self.assertIsNone(
                            repo.list_orders(next_cursor, status=status, sort=sort).error
                        )
                        query = parse_qs(urlsplit(client.get.call_args.kwargs["endpoint"]).query)
                        self.assertEqual(query["sort"], [sort.value])
                        self.assertEqual(query.get("status"), [status.name] if status else None)
                        self.assertEqual(query.get("cursor"), [cursor] if next_cursor else None)

    def test_list_task_captures_filter_sort_and_forwards_them_through_service(self):
        service_module = importlib.import_module("atlaspress_test.core.order.order_service")
        tasks = importlib.import_module("atlaspress_test.core.order.tasks")
        repo = Mock(spec=repository_module.OrderRepository)
        page = models.OrderPage([], None)
        repo.list_orders.return_value = models.OrderPageResult(page, None)
        service = service_module.OrderService(repo)
        callback = Mock()
        task = tasks.ListOrdersTask(
            service,
            "cursor",
            callback,
            status=models.OrderStatus.SHIPPED,
            sort=models.OrderSort.OLDEST,
        )
        task.finished(task.run())
        repo.list_orders.assert_called_once_with(
            "cursor",
            feedback=task._feedback,
            status=models.OrderStatus.SHIPPED,
            sort=models.OrderSort.OLDEST,
        )
        callback.assert_called_once_with(page, None)

    def test_detail_route_and_structured_errors(self):
        client = Mock()
        client.get.return_value.content_json.return_value = order_json()
        repo = repository_module.OrderRepository(client)
        public_id = order_json()["publicOrderId"]
        result = repo.get_order_by_public_id(public_id)
        self.assertIsInstance(result, models.OrderDetailResult)
        self.assertEqual(result.data.summary.public_order_id, public_id)
        client.get.assert_called_with(endpoint=f"/functions/v1/orders/{public_id}")
        client.get.return_value.is_success.return_value = False
        client.get.return_value.status_code.return_value = 401
        client.get.return_value.content_json.return_value = {"error": "Expired", "details": []}
        self.assertEqual(repo.list_orders().error.status_code, 401)

    def test_malformed_response_is_safe(self):
        client = Mock()
        repo = repository_module.OrderRepository(client)
        for payload in (None, [], {}, {"orders": [], "nextCursor": 1}):
            client.get.return_value.content_json.return_value = payload
            self.assertIsNotNone(repo.list_orders().error)

    def test_page_and_detail_keep_their_own_result_types_on_failure(self):
        client = Mock()
        repo = repository_module.OrderRepository(client)
        client.get.return_value.content_json.return_value = {"orders": [], "nextCursor": None}
        self.assertIsInstance(repo.list_orders(), models.OrderPageResult)
        for success in (False, True):
            client.get.return_value.is_success.return_value = success
            client.get.return_value.status_code.return_value = 400 if not success else 200
            client.get.return_value.content_json.return_value = {"error": "Invalid request"}
            page_result = repo.list_orders()
            detail_result = repo.get_order_by_public_id(order_json()["publicOrderId"])
            self.assertIsInstance(page_result, models.OrderPageResult)
            self.assertIsInstance(detail_result, models.OrderDetailResult)
            self.assertIsNone(page_result.data)
            self.assertIsNone(detail_result.data)
            self.assertIsNotNone(page_result.error)
            self.assertIsNotNone(detail_result.error)

    def test_service_unwraps_specific_results_and_uses_public_id_lookup(self):
        service_module = importlib.import_module("atlaspress_test.core.order.order_service")
        repository = Mock(spec=repository_module.OrderRepository)
        page = models.OrderPage([], None)
        detail = models.OrderDetail.from_json(order_json())
        repository.list_orders.return_value = models.OrderPageResult(page, None)
        repository.get_order_by_public_id.return_value = models.OrderDetailResult(detail, None)
        service = service_module.OrderService(repository)
        self.assertIs(service.list_orders(), page)
        self.assertIs(service.get_order(detail.summary.public_order_id), detail)
        repository.get_order_by_public_id.assert_called_once_with(
            detail.summary.public_order_id,
            feedback=None,
        )

    def test_preview_repr_does_not_expose_signed_url(self):
        detail = models.OrderDetail.from_json(order_json(mockup=preview()))
        self.assertNotIn(detail.mockup.url, repr(detail.mockup))
        self.assertNotIn(detail.mockup.url, repr(detail))

    def test_auth_uses_only_the_user_access_token(self):
        client = signed_in_client("genuine-session")
        request, _ = client._prepare("/functions/v1/orders")
        self.assertEqual(bytes(request.rawHeader(b"Authorization")), b"Bearer genuine-session")
        self.assertFalse(request.hasRawHeader(b"apikey"))
        response, _ = http_module.HttpClient("http://localhost")._prepare("/functions/v1/orders")
        self.assertEqual(response.status_code(), 401)

    def test_task_preserves_structured_error_and_cancelled_callback_is_suppressed(self):
        service_module = importlib.import_module("atlaspress_test.core.order.order_service")
        tasks = importlib.import_module("atlaspress_test.core.order.tasks")
        for task_class, method in (
            (tasks.ListOrdersTask, "list_orders"),
            (tasks.GetOrderDetailTask, "get_order"),
        ):
            with self.subTest(task=task_class.__name__):
                service = Mock()
                getattr(service, method).side_effect = service_module.OrderRequestError(error(401))
                callback = Mock()
                task = task_class(service, None, callback)
                task.finished(task.run())
                self.assertEqual(callback.call_args.args[1].status_code, 401)
                task.cancel()
                self.assertTrue(task._feedback.isCanceled())
                callback.reset_mock()
                task.finished(False)
                callback.assert_not_called()

    def test_order_tasks_handle_unexpected_errors_and_skip_cancelled_requests(self):
        tasks = importlib.import_module("atlaspress_test.core.order.tasks")
        for task_class, method in (
            (tasks.ListOrdersTask, "list_orders"),
            (tasks.GetOrderDetailTask, "get_order"),
        ):
            with self.subTest(task=task_class.__name__):
                service = Mock()
                request = getattr(service, method)
                request.side_effect = RuntimeError("SENSITIVE_SERVER_DIAGNOSTICS")
                callback = Mock()
                task = task_class(service, None, callback)
                task.finished(task.run())
                self.assertEqual(
                    callback.call_args.args[1].message, "Could not load order information."
                )
                task.cancel()
                request.reset_mock()
                self.assertFalse(task.run())
                request.assert_not_called()

    def test_detail_task_uses_public_id(self):
        tasks = importlib.import_module("atlaspress_test.core.order.tasks")
        service = Mock()
        service.get_order.return_value = models.OrderDetail.from_json(order_json())
        callback = Mock()
        public_id = order_json()["publicOrderId"]
        task = tasks.GetOrderDetailTask(service, public_id, callback)
        task.finished(task.run())
        service.get_order.assert_called_once_with(public_id, feedback=task._feedback)
        self.assertEqual(callback.call_args.args[0].summary.public_order_id, public_id)


class DialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.window = QMainWindow()
        self.iface = Mock()
        self.iface.mainWindow.return_value = self.window
        self.manager = TaskManager()
        self.service = Mock()
        self.controller = controller_module.OrderHistoryController(
            self.iface,
            order_service=self.service,
            task_manager=self.manager,
        )
        self.controller.show()
        self.dialog = self.controller._dialog

    def tearDown(self):
        APP.setActiveWindow(None)
        APP.processEvents()
        self.controller.unload()
        self.window.close()
        self.window.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()

    def load_page(self, numbers=(1,), cursor=None):
        self.manager.finish(
            models.OrderPage(
                [models.OrderSummary.from_json(order_json(number)) for number in numbers],
                cursor,
            )
        )

    def open_detail(self, **changes):
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        self.manager.finish(models.OrderDetail.from_json(order_json(**changes)))

    def select_status(self, status):
        self.dialog.statusFilterComboBox.setCurrentIndex(
            self.dialog.statusFilterComboBox.findData(status)
        )

    def saved_quote(self, status: str = "OPEN", number: int = 9) -> Any:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        return checkout.UnpaidQuote(
            quote_id=order_json(number)["publicOrderId"],
            product_name="Poster",
            quantity=1,
            destination="Québec",
            currency="USD",
            total=46.40,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            status=checkout.UnpaidQuoteStatus(status),
            stripe_session_id="cs_test_existing" if status == "OPEN" else None,
        )

    def show_saved_quotes(self, *quotes: object, checkout_service: Mock | None = None) -> Mock:
        if checkout_service is None:
            checkout_service = Mock()

        self.controller.set_session(self.service, checkout_service)
        self.controller.show()
        self.load_page()
        self.manager.finish(list(quotes))
        return checkout_service

    def activate_history_row(self, row: int) -> None:
        index = self.dialog.orders_model.index(row, 0)
        self.dialog.ordersListView.activated.emit(index)

    def test_cancelling_checkout_task_allows_retry(self) -> None:
        self.show_saved_quotes(self.saved_quote())
        self.activate_history_row(0)
        self.dialog.checkoutButton.click()
        task = self.manager.tasks[-1]
        task.cancel()
        task.finished(False)

        self.assertTrue(self.dialog.checkoutButton.isEnabled())
        self.assertTrue(self.dialog.cancelCheckoutButton.isEnabled())
        self.dialog.checkoutButton.click()
        self.assertIsNot(self.manager.tasks[-1], task)

    def test_resume_completion_after_back_preserves_new_detail(self) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = self.saved_quote()
        service = self.show_saved_quotes(quote)
        service.create_checkout.return_value = checkout.CheckoutResponse(
            "https://checkout.example.test/pay",
            "cs_test_existing",
            quote.expires_at.isoformat(),
            checkout.CheckoutTotals(40, 5, 1.40, 46.40),
        )
        self.activate_history_row(0)
        self.dialog.checkoutButton.click()
        resume_task = self.manager.tasks[-1]
        self.dialog.backButton.click()
        self.activate_history_row(1)
        self.manager.finish(models.OrderDetail.from_json(order_json()))

        with patch.object(controller_module.QDesktopServices, "openUrl") as open_url:
            resume_task.finished(resume_task.run())

        open_url.assert_not_called()
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.detailScreenPage)
        self.assertEqual(self.dialog.orderIdLabel.toolTip(), order_json()["publicOrderId"])
        service.list_unpaid_quotes.return_value = [quote]
        quote_task = self.manager.tasks[-1]
        quote_task.finished(quote_task.run())
        service.list_unpaid_quotes.assert_called_once()
        self.assertEqual(self.dialog.orderIdLabel.toolTip(), order_json()["publicOrderId"])

    def test_checkout_response_after_filter_change_updates_quotes_without_opening_browser(
        self,
    ) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = self.saved_quote("NOT_STARTED")
        started = self.saved_quote()
        service = self.show_saved_quotes(quote)
        service.create_checkout.return_value = checkout.CheckoutResponse(
            "https://checkout.example.test/pay",
            started.stripe_session_id,
            started.expires_at.isoformat(),
            checkout.CheckoutTotals(40, 5, 1.40, 46.40),
        )
        service.list_unpaid_quotes.return_value = [started]
        self.activate_history_row(0)
        self.dialog.checkoutButton.click()
        start_task = self.manager.tasks[-1]

        self.dialog.backButton.click()
        self.select_status(checkout.UnpaidQuoteStatus.OPEN)
        with patch.object(controller_module.QDesktopServices, "openUrl") as open_url:
            start_task.finished(start_task.run())

        open_url.assert_not_called()
        read = self.manager.tasks[-1]
        read.finished(read.run())
        self.assertIs(
            self.dialog.statusFilterComboBox.currentData(), checkout.UnpaidQuoteStatus.OPEN
        )
        model = self.dialog.orders_model
        self.assertEqual(model.index(0, 0).data(model.UnpaidQuoteRole), started)

    def test_checkout_response_from_previous_account_is_ignored(self) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = self.saved_quote()
        original_service = self.show_saved_quotes(quote)
        self.activate_history_row(0)
        self.dialog.checkoutButton.click()
        resume = self.manager.tasks[-1]
        new_service = Mock()
        self.controller.set_session(Mock(), new_service)
        self.controller.show()
        self.load_page((2,))
        self.manager.finish([])

        result = checkout.CheckoutResponse(
            "https://checkout.example.test/pay",
            quote.stripe_session_id,
            quote.expires_at.isoformat(),
            checkout.CheckoutTotals(40, 5, 1.40, 46.40),
        )
        with patch.object(controller_module.QDesktopServices, "openUrl") as open_url:
            resume._callback(result, None)

        open_url.assert_not_called()
        original_service.list_unpaid_quotes.assert_not_called()
        new_service.list_unpaid_quotes.assert_not_called()
        self.assertTrue(resume.isCanceled())
        self.assertEqual(self.dialog.orders_model.rowCount(), 1)

    def test_cancel_reports_payment_processing_while_status_is_refreshed(self) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = self.saved_quote()
        service = self.show_saved_quotes(quote)
        service.cancel_checkout.return_value = checkout.CheckoutCancellation.PROCESSING
        self.activate_history_row(0)
        with patch.object(
            controller_module.QMessageBox,
            "question",
            return_value=controller_module.QMessageBox.StandardButton.Yes,
        ):
            self.dialog.cancelCheckoutButton.click()

        task = self.manager.tasks[-1]
        task.finished(task.run())
        self.assertEqual(
            service.cancel_checkout.call_args.args, (quote.quote_id, quote.stripe_session_id)
        )
        self.assertEqual(self.dialog.statusBadgeLabel.text(), "Payment processing")
        self.assertTrue(self.dialog.cancelCheckoutButton.isHidden())

    def test_refresh_processing_quote_opens_verified_order_in_same_dialog(self) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = self.saved_quote("PROCESSING")
        paid = models.OrderDetail.from_json(order_json(9))
        repository = Mock()
        repository.list_unpaid_quotes.return_value = ([], None)
        repository.get_checkout_status.return_value = checkout.CheckoutStatusResponseResult(
            checkout.CheckoutStatusResponse(
                quote.quote_id,
                checkout.CheckoutStatus.SUCCEEDED,
                paid.summary.public_order_id,
                "2026-12-16",
            ),
            None,
        )
        service = checkout_service_module.CheckoutService(repository)
        self.show_saved_quotes(quote, checkout_service=Mock(wraps=service))
        self.service.get_order.return_value = paid
        self.service.list_orders.return_value = models.OrderPage([paid.summary], None)
        self.activate_history_row(0)
        self.dialog.refreshOrdersButton.click()
        request = self.manager.tasks[-1]
        request.finished(request.run())
        self.assertEqual(
            [call[0] for call in repository.method_calls],
            ["list_unpaid_quotes", "get_checkout_status"],
        )

        for task in self.manager.tasks[self.manager.tasks.index(request) + 1 :]:
            task.finished(task.run())

        self.assertIs(
            self.dialog.detailStackedWidget.currentWidget(), self.dialog.detailContentPage
        )
        self.assertEqual(self.dialog.statusBadgeLabel.text(), "Paid")
        self.assertEqual(self.dialog.orderIdLabel.toolTip(), paid.summary.public_order_id)
        self.dialog.backButton.click()
        model = self.dialog.orders_model
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.index(0, 0).data(model.OrderRole), paid.summary)

    def test_checkout_expiry_reloads_quotes_after_pending_detail_refresh(self) -> None:
        checkout = importlib.import_module("atlaspress_test.core.checkout.models")
        opened = replace(
            self.saved_quote(), expires_at=datetime.now(timezone.utc) + timedelta(milliseconds=200)
        )
        saved = self.saved_quote("NOT_STARTED")
        service = self.show_saved_quotes(opened)
        service.refresh_unpaid_quote.return_value = checkout.UnpaidQuoteRefresh([], None)
        service.list_unpaid_quotes.return_value = [saved]
        self.activate_history_row(0)
        self.dialog.refreshOrdersButton.click()
        refresh = self.manager.tasks[-1]
        self.dialog.backButton.click()
        QTest.qWait(1200)
        self.assertEqual(self.dialog.orders_model.rowCount(), 1)

        refresh.finished(refresh.run())
        follow_up = self.manager.tasks[-1]
        self.assertIsNot(follow_up, refresh)
        follow_up.finished(follow_up.run())
        model = self.dialog.orders_model
        self.assertEqual(model.index(0, 0).data(model.UnpaidQuoteRole), saved)

    def test_paid_list_error_keeps_saved_quotes_visible_and_retryable(self) -> None:
        quote = self.saved_quote()
        checkout_service = Mock()
        self.controller.set_session(self.service, checkout_service)
        self.controller.show()
        self.manager.finish(failure=error(500))
        self.manager.finish([quote])
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listContentPage)
        self.assertTrue(self.dialog.pageRetryButton.isVisible())
        self.assertEqual(self.dialog.orders_model.rowCount(), 1)

        self.dialog.pageRetryButton.click()
        self.load_page()
        self.manager.finish([quote])
        self.assertEqual(self.dialog.orders_model.rowCount(), 2)
        self.assertFalse(self.dialog.pageRetryButton.isVisible())

    def test_oldest_first_reverses_saved_quotes_within_their_group(self) -> None:
        newer, older = self.saved_quote(number=9), self.saved_quote(number=10)
        self.show_saved_quotes(newer, older)
        model = self.dialog.orders_model
        self.assertEqual(model.index(0, 0).data(model.UnpaidQuoteRole), newer)
        self.dialog.sortOrderComboBox.setCurrentIndex(1)
        self.load_page()
        self.manager.finish([newer, older])
        self.assertEqual(model.index(0, 0).data(model.UnpaidQuoteRole), older)
        self.assertEqual(model.index(1, 0).data(model.UnpaidQuoteRole), newer)
        self.assertIsNotNone(model.index(2, 0).data(model.OrderRole))

    def test_query_controls_use_existing_labels_and_backend_values(self):
        combo = self.dialog.statusFilterComboBox
        self.assertEqual(combo.count(), len(models.OrderStatus) + 1)
        self.assertEqual(combo.itemText(0), "All orders")
        self.assertIsNone(combo.itemData(0))
        for i, status in enumerate(models.OrderStatus, 1):
            self.assertEqual(combo.itemText(i), status.value)
            self.assertIs(combo.itemData(i), status)
        self.assertEqual(self.dialog.sortOrderComboBox.currentText(), "Newest first")
        self.assertFalse(self.dialog.queryControlsWidget.isHidden())

    def test_filter_sort_and_reset_are_keyboard_usable(self):
        APP.setActiveWindow(self.dialog)
        APP.processEvents()
        self.dialog.statusFilterComboBox.setFocus()
        QTest.keyClick(self.dialog.statusFilterComboBox, Qt.Key.Key_End)
        self.assertIs(self.manager.tasks[-1]._status, models.OrderStatus.FAILED)
        QTest.keyClick(self.dialog.statusFilterComboBox, Qt.Key.Key_Tab)
        self.assertTrue(self.dialog.sortOrderComboBox.hasFocus())
        QTest.keyClick(self.dialog.sortOrderComboBox, Qt.Key.Key_End)
        self.assertIs(self.manager.tasks[-1]._sort, models.OrderSort.OLDEST)
        QTest.keyClick(self.dialog.sortOrderComboBox, Qt.Key.Key_Tab)
        self.assertTrue(self.dialog.resetFiltersButton.hasFocus())
        QTest.keyClick(self.dialog.resetFiltersButton, Qt.Key.Key_Space)
        self.assertIsNone(self.manager.tasks[-1]._status)
        self.assertIs(self.manager.tasks[-1]._sort, models.OrderSort.NEWEST)

    def test_processing_filter_and_details_stay_in_my_orders(self) -> None:
        checkout_models = importlib.import_module("atlaspress_test.core.checkout.models")
        checkout_service = Mock()
        self.controller.set_session(self.service, checkout_service)
        self.controller.show()
        self.load_page()
        processing = checkout_models.UnpaidQuote(
            quote_id="00000000-0000-4000-8000-000000000009",
            product_name="Poster",
            quantity=1,
            destination="Québec",
            currency="USD",
            total=46.40,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            status=checkout_models.UnpaidQuoteStatus.PROCESSING,
            stripe_session_id=None,
        )
        opened = checkout_models.UnpaidQuote(
            quote_id="00000000-0000-4000-8000-000000000010",
            product_name="Canvas",
            quantity=1,
            destination="Toronto",
            currency="USD",
            total=49.93,
            expires_at=processing.expires_at,
            status=checkout_models.UnpaidQuoteStatus.OPEN,
            stripe_session_id="cs_test_existing",
        )
        self.manager.finish([processing, opened])

        self.select_status(checkout_models.UnpaidQuoteStatus.PROCESSING)
        self.manager.finish([processing, opened])

        model = self.dialog.orders_model
        self.assertEqual(model.rowCount(), 1)
        self.dialog.ordersListView.activated.emit(model.index(0, 0))
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.detailScreenPage)
        self.assertEqual(self.dialog.statusBadgeLabel.text(), "Payment processing")
        self.assertTrue(self.dialog.checkoutButton.isHidden())
        self.assertTrue(self.dialog.cancelCheckoutButton.isHidden())
        self.controller._open_unpaid_checkout()
        checkout_service.create_checkout.assert_not_called()

        self.dialog.backButton.click()
        self.select_status(checkout_models.UnpaidQuoteStatus.OPEN)
        self.manager.finish([processing, opened])
        self.dialog.ordersListView.activated.emit(model.index(0, 0))
        self.assertEqual(self.dialog.checkoutButton.text(), "Resume checkout")
        self.assertTrue(self.dialog.checkoutButton.isVisible())
        self.assertTrue(self.dialog.cancelCheckoutButton.isVisible())

    def test_changing_status_cancels_request_clears_cursor_and_ignores_old_results(self):
        self.load_page(tuple(range(1, 21)), "old-cursor")
        self.controller.load_more()
        old_task = self.manager.tasks[-1]
        self.select_status(models.OrderStatus.SHIPPED)
        task = self.manager.tasks[-1]
        self.assertTrue(old_task.isCanceled())
        self.assertIsNone(task._cursor)
        self.assertIs(task._status, models.OrderStatus.SHIPPED)
        self.assertEqual(self.dialog.orders_model.rowCount(), 0)
        self.assertIsNone(self.controller._cursor)
        old_task._callback(
            models.OrderPage([models.OrderSummary.from_json(order_json())], "stale-cursor"), None
        )
        self.assertEqual(self.dialog.orders_model.rowCount(), 0)
        self.assertIs(self.controller._list_task, task)
        self.assertIsNone(self.controller._cursor)
        self.load_page(())
        self.assertEqual(self.dialog.emptyTitleLabel.text(), "No orders match the selected status.")
        self.assertFalse(self.dialog.queryControlsWidget.isHidden())

    def test_sort_changes_immediately_and_reset_issues_only_one_default_request(self):
        self.select_status(models.OrderStatus.PAID)
        self.dialog.sortOrderComboBox.setCurrentIndex(1)
        self.assertIs(self.manager.tasks[-1]._sort, models.OrderSort.OLDEST)
        count = len(self.manager.tasks)
        self.dialog.resetFiltersButton.click()
        self.assertEqual(len(self.manager.tasks), count + 1)
        self.assertIsNone(self.manager.tasks[-1]._status)
        self.assertIs(self.manager.tasks[-1]._sort, models.OrderSort.NEWEST)
        self.assertEqual(self.dialog.statusFilterComboBox.currentIndex(), 0)
        self.assertEqual(self.dialog.sortOrderComboBox.currentIndex(), 0)
        self.dialog.resetFiltersButton.click()
        self.assertEqual(len(self.manager.tasks), count + 1)

    def test_filtered_pagination_retry_and_manual_refresh_keep_query(self):
        self.select_status(models.OrderStatus.PAID)
        self.dialog.sortOrderComboBox.setCurrentIndex(1)
        self.load_page(tuple(range(1, 21)), "filtered-cursor")
        self.controller.load_more()
        self.assertEqual(self.manager.tasks[-1]._cursor, "filtered-cursor")
        self.manager.finish(failure=error(500))
        self.dialog.pageRetryButton.click()
        self.assertEqual(self.manager.tasks[-1]._cursor, "filtered-cursor")
        self.load_page((21,))
        self.dialog.refreshOrdersButton.click()
        self.assertIsNone(self.manager.tasks[-1]._cursor)
        for task in self.manager.tasks[3:]:
            self.assertIs(task._status, models.OrderStatus.PAID)
            self.assertIs(task._sort, models.OrderSort.OLDEST)
        self.assertIs(self.dialog.statusFilterComboBox.currentData(), models.OrderStatus.PAID)
        self.assertIs(self.dialog.sortOrderComboBox.currentData(), models.OrderSort.OLDEST)

    def test_list_loads_on_open_without_periodic_or_activation_refresh(self):
        self.assertEqual(len(self.manager.tasks), 1)
        self.load_page(tuple(range(1, 21)), "next")
        count = len(self.manager.tasks)
        self.dialog.activated.emit()
        APP.processEvents()
        QTest.qWait(30)
        self.assertEqual(len(self.manager.tasks), count)
        timers = [
            timer
            for timer in self.controller.findChildren(QTimer)
            if timer.parent() is self.controller
        ]
        self.assertEqual(timers, [self.controller._preview_timeout])
        self.assertTrue(timers[0].isSingleShot())

    def test_refresh_button_restarts_pagination_and_discards_previous_results(self):
        self.load_page(tuple(range(1, 21)), "page-2")
        self.controller.load_more()
        previous = self.manager.tasks[-1]
        count = len(self.manager.tasks)
        self.dialog.refreshOrdersButton.click()
        current = self.manager.tasks[-1]
        self.assertEqual(len(self.manager.tasks), count + 1)
        self.assertTrue(previous.isCanceled())
        self.assertIsNone(current._cursor)
        self.assertIsNone(self.controller._cursor)
        self.assertEqual(self.dialog.orders_model.rowCount(), 0)
        previous._callback(
            models.OrderPage([models.OrderSummary.from_json(order_json(21))], "old-next"), None
        )
        self.assertIs(self.controller._list_task, current)
        self.assertEqual(self.dialog.orders_model.rowCount(), 0)
        self.load_page((22, 1), "new-next")
        self.assertEqual(
            [item.public_order_id for item in self.dialog.orders_model.orders],
            [order_json(22)["publicOrderId"], order_json(1)["publicOrderId"]],
        )
        self.assertEqual(self.controller._cursor, "new-next")

    def test_manual_list_refresh_failure_requires_deliberate_retry(self):
        self.load_page()
        self.dialog.refreshOrdersButton.click()
        self.manager.finish(failure=error(500))
        count = len(self.manager.tasks)
        APP.processEvents()
        self.dialog.activated.emit()
        self.assertEqual(len(self.manager.tasks), count)
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listErrorPage)
        self.dialog.listRetryButton.click()
        self.assertEqual(len(self.manager.tasks), count + 1)
        self.assertIsNone(self.manager.tasks[-1]._cursor)

    def test_query_errors_preserve_controls_and_401_hides_them(self):
        self.select_status(models.OrderStatus.SHIPPED)
        for status_code in (400, 500):
            self.manager.finish(failure=error(status_code))
            self.assertFalse(self.dialog.queryControlsWidget.isHidden())
            self.assertIs(
                self.dialog.statusFilterComboBox.currentData(), models.OrderStatus.SHIPPED
            )
            self.dialog.listRetryButton.click()
            self.assertIs(self.manager.tasks[-1]._status, models.OrderStatus.SHIPPED)
        self.manager.finish(failure=error(401))
        self.assertTrue(self.dialog.queryControlsWidget.isHidden())
        self.assertIsNone(self.controller._service)

    def test_detail_outside_filter_stays_open_but_leaves_cached_list(self):
        self.select_status(models.OrderStatus.PAID)
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        self.manager.finish(models.OrderDetail.from_json(order_json()))
        self.dialog.refreshOrdersButton.click()
        self.manager.finish(models.OrderDetail.from_json(order_json(status="SHIPPED")))
        self.assertEqual(self.dialog.statusBadgeLabel.text(), "Shipped")
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.detailScreenPage)
        self.assertEqual(self.dialog.orders_model.rowCount(), 0)
        count = len(self.manager.tasks)
        self.controller.back_to_orders()
        self.assertEqual(len(self.manager.tasks), count)
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listEmptyPage)
        self.assertIs(self.dialog.statusFilterComboBox.currentData(), models.OrderStatus.PAID)

    def test_close_reopen_resets_query_without_duplicate_requests(self):
        self.select_status(models.OrderStatus.DELIVERED)
        self.dialog.sortOrderComboBox.setCurrentIndex(1)
        self.dialog.close()
        count = len(self.manager.tasks)
        self.controller.show()
        self.assertEqual(len(self.manager.tasks), count + 1)
        self.assertIsNone(self.manager.tasks[-1]._status)
        self.assertIs(self.manager.tasks[-1]._sort, models.OrderSort.NEWEST)

    def test_detail_refresh_updates_status_without_loading_page_or_preview_retry(self):
        self.controller._network = Mock()
        self.controller._network.get.return_value = ImageReply(failed=True)
        self.open_detail(mockup=preview())
        self.controller._reply.finished.emit()
        self.dialog.refreshOrdersButton.click()
        self.assertIs(
            self.dialog.detailStackedWidget.currentWidget(), self.dialog.detailContentPage
        )
        self.manager.finish(
            models.OrderDetail.from_json(order_json(status="SHIPPED", mockup=preview()))
        )
        self.assertEqual(self.dialog.statusBadgeLabel.text(), "Shipped")
        self.assertEqual(self.dialog.orders_model.orders[0].status, models.OrderStatus.SHIPPED)
        self.controller._network.get.assert_called_once()
        self.assertIs(self.dialog.mockupStackedWidget.currentWidget(), self.dialog.mockupErrorPage)

    def test_detail_refresh_temporary_failure_retains_content_but_404_is_unavailable(self):
        self.open_detail()
        self.dialog.refreshOrdersButton.click()
        self.manager.finish(failure=error(500))
        self.assertEqual(self.dialog.totalValueLabel.text(), "USD 58.00")
        self.assertIs(
            self.dialog.detailStackedWidget.currentWidget(), self.dialog.detailContentPage
        )
        self.dialog.refreshOrdersButton.click()
        self.manager.finish(failure=error(404))
        self.assertIs(self.dialog.detailStackedWidget.currentWidget(), self.dialog.detailErrorPage)

    def test_menu_single_instance_empty_and_close_cleanup(self):
        self.assertEqual(self.controller.action.text(), "My Orders")
        web_menu = QMenu(self.window)
        submenu = web_menu.addMenu("atlaspress")
        self.iface.webMenu.return_value = web_menu
        self.iface.addPluginToWebMenu.side_effect = lambda name, action: submenu.addAction(action)
        self.controller.install()
        self.iface.addPluginToWebMenu.assert_called_once_with("Atlas Press", self.controller.action)
        self.assertEqual(submenu.title(), "Atlas Press")
        self.assertFalse(submenu.icon().isNull())
        self.assertTrue(submenu.menuAction().isIconVisibleInMenu())
        self.load_page(numbers=())
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listEmptyPage)
        self.controller.show()
        self.assertIs(self.controller._dialog, self.dialog)
        self.dialog.close()
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertIsNone(self.controller._service)
        self.assertTrue(all(not spinner._timer.isActive() for spinner in self.dialog._spinners))

    def test_server_order_pagination_failure_retry_and_back(self):
        self.load_page((2, 1), "opaque")
        first_rows = list(self.dialog.orders_model.orders)
        self.controller.load_more()
        self.assertEqual(self.manager.tasks[-1]._cursor, "opaque")
        self.manager.finish(failure=error(500))
        self.assertEqual(self.dialog.orders_model.orders, first_rows)
        self.assertEqual(self.controller._cursor, "opaque")
        self.controller.load_more()
        self.manager.finish(models.OrderPage([models.OrderSummary.from_json(order_json(3))], None))
        self.assertEqual(self.dialog.orders_model.orders[:2], first_rows)
        self.assertEqual(len(self.dialog.orders_model.orders), 3)
        self.assertFalse(self.dialog.orders_model.canFetchMore())
        count = len(self.manager.tasks)
        self.controller.open_order(order_json()["publicOrderId"])
        self.manager.finish(models.OrderDetail.from_json(order_json(product=None)))
        self.assertEqual(self.dialog.productDetailLabel.text(), "Product details unavailable")
        self.assertEqual(self.dialog.totalValueLabel.text(), "USD 58.00")
        self.assertEqual(self.dialog.paidAtLabel.text(), "Not available")
        self.controller.back_to_orders()
        self.assertEqual(len(self.manager.tasks), count + 1)
        self.assertEqual(len(self.dialog.orders_model.orders), 3)

    def test_native_list_fetches_next_page_when_scrolled(self):
        self.load_page(tuple(range(1, 21)), "scroll-cursor")
        APP.processEvents()
        self.dialog.ordersListView.scrollToBottom()
        QTest.qWait(30)
        self.assertEqual(len(self.manager.tasks), 2)
        self.assertEqual(self.manager.tasks[-1]._cursor, "scroll-cursor")
        self.dialog.ordersListView.scrollToBottom()
        APP.processEvents()
        self.assertEqual(len(self.manager.tasks), 2)
        self.manager.finish(
            models.OrderPage(
                [models.OrderSummary.from_json(order_json(21))],
                None,
            )
        )
        self.dialog.ordersListView.scrollToBottom()
        APP.processEvents()
        self.assertEqual(len(self.manager.tasks), 2)
        self.assertEqual(self.dialog.orders_model.rowCount(), 21)

    def test_failed_scroll_request_pauses_until_explicit_retry(self):
        self.load_page(tuple(range(1, 21)), "retry-cursor")
        self.dialog.orders_model.fetchMore()
        self.manager.finish(failure=error(500))
        self.dialog.ordersListView.scrollToBottom()
        APP.processEvents()
        self.assertEqual(len(self.manager.tasks), 2)
        self.assertFalse(self.dialog.orders_model.canFetchMore())
        self.assertFalse(self.dialog.pageRetryButton.isHidden())
        self.dialog.pageRetryButton.click()
        self.assertEqual(len(self.manager.tasks), 3)
        self.assertEqual(self.manager.tasks[-1]._cursor, "retry-cursor")

    def test_native_row_activation_uses_public_id_and_preserves_scroll(self):
        self.load_page(tuple(range(1, 21)))
        APP.processEvents()
        self.dialog.ordersListView.scrollToBottom()
        APP.processEvents()
        position = self.dialog.ordersListView.verticalScrollBar().value()
        self.dialog.ordersListView.activated.emit(self.dialog.orders_model.index(19, 0))
        self.assertEqual(self.manager.tasks[-1]._public_order_id, order_json(20)["publicOrderId"])
        self.manager.finish(models.OrderDetail.from_json(order_json(20)))
        count = len(self.manager.tasks)
        self.controller.back_to_orders()
        APP.processEvents()
        self.assertEqual(len(self.manager.tasks), count)
        self.assertEqual(self.dialog.ordersListView.verticalScrollBar().value(), position)

    def test_clicking_card_details_action_opens_the_order(self):
        self.load_page()
        QTest.qWait(20)
        view = self.dialog.ordersListView
        rect = view.visualRect(self.dialog.orders_model.index(0, 0))
        point = rect.bottomRight()
        point.setX(point.x() - 55)
        point.setY(point.y() - 25)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.manager.tasks[-1]._public_order_id, order_json()["publicOrderId"])
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.detailScreenPage)
        self.dialog.backButton.click()
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.listScreenPage)

    def test_card_wraps_long_products_and_respects_larger_fonts(self):
        self.load_page()
        view = self.dialog.ordersListView
        delegate = view.itemDelegate()
        option = QStyleOptionViewItem()
        option.initFrom(view)
        option.rect = QRect(0, 0, 450, 0)
        index = self.dialog.orders_model.index(0, 0)
        short_height = delegate.sizeHint(option, index).height()
        self.dialog.orders_model.clear()
        product = {
            "name": "A detailed product description " * 8,
            "type": "poster",
            "widthIn": 24,
            "heightIn": 18,
        }
        self.dialog.append_orders([models.OrderSummary.from_json(order_json(product=product))])
        index = self.dialog.orders_model.index(0, 0)
        long_height = delegate.sizeHint(option, index).height()
        self.assertGreater(long_height, short_height)
        option.font = QFont(option.font)
        option.font.setPointSize(20)
        self.assertGreater(delegate.sizeHint(option, index).height(), long_height)

    def test_absent_preview_is_compact_and_id_tooltip_clears(self):
        self.open_detail()
        self.assertEqual(self.dialog.orderIdLabel.toolTip(), order_json()["publicOrderId"])
        self.assertLessEqual(self.dialog.mockupOuterStackedWidget.maximumHeight(), 80)
        self.dialog.close()
        self.assertEqual(self.dialog.orderIdLabel.toolTip(), "")

    def test_refresh_discards_stale_callbacks(self):
        old_task = self.manager.tasks[-1]
        self.load_page()
        self.controller.refresh_orders()
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertIsNone(self.controller._cursor)
        self.assertIs(self.controller._service, self.service)
        old_task._callback(
            models.OrderPage([models.OrderSummary.from_json(order_json())], None), None
        )
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.load_page((2,))
        self.assertEqual(len(self.dialog.orders_model.orders), 1)
        self.dialog.close()
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertEqual(self.dialog.orderIdLabel.text(), "")
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listAuthPage)

    def test_reload_with_another_user_starts_clean_and_ignores_old_callbacks(self) -> None:
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        old_task = self.manager.tasks[-1]
        old_dialog = self.dialog
        self.controller.unload()
        replacement_service = Mock()
        self.controller = controller_module.OrderHistoryController(
            self.iface, order_service=replacement_service, task_manager=self.manager
        )
        self.controller.show()
        self.dialog = self.controller._dialog
        old_task._callback(models.OrderDetail.from_json(order_json()), None)
        self.assertEqual(old_dialog.orders_model.orders, [])
        self.assertEqual(old_dialog.orderIdLabel.text(), "")
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertEqual(self.dialog.orderIdLabel.text(), "")
        self.assertIsNone(self.dialog._pixmap)
        self.assertIs(self.manager.tasks[-1]._service, replacement_service)
        self.load_page((2,))
        self.assertEqual(
            self.dialog.orders_model.orders[0].public_order_id, order_json(2)["publicOrderId"]
        )

    def test_switching_accounts_cancels_old_requests_and_clears_visible_orders(self) -> None:
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        old_task = self.manager.tasks[-1]

        self.controller.set_session(None)
        self.assertFalse(self.controller.action.isEnabled())
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertEqual(self.dialog.orderIdLabel.text(), "")

        replacement_service = Mock()
        self.controller.set_session(replacement_service)
        self.controller.action.trigger()
        self.assertIs(self.manager.tasks[-1]._service, replacement_service)
        self.load_page((2,))
        old_task._callback(models.OrderDetail.from_json(order_json()), None)
        self.assertTrue(self.controller.action.isEnabled())
        self.assertEqual(self.dialog.orderIdLabel.text(), "")
        self.assertEqual(
            self.dialog.orders_model.orders[0].public_order_id, order_json(2)["publicOrderId"]
        )

    def test_signed_out_shows_instructions_without_request(self) -> None:
        window = QMainWindow()
        iface = Mock()
        iface.mainWindow.return_value = window
        manager = TaskManager()
        controller = controller_module.OrderHistoryController(iface, task_manager=manager)
        try:
            controller.show()
            dialog = controller._dialog
            self.assertIs(dialog.listStackedWidget.currentWidget(), dialog.listAuthPage)
            self.assertIn("Sign In", dialog.authConfigLabel.text())
            self.assertEqual(manager.tasks, [])
        finally:
            controller.unload()
            window.deleteLater()

    def test_stale_detail_after_back_is_ignored(self):
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        old_task = self.manager.tasks[-1]
        self.controller.back_to_orders()
        old_task._callback(models.OrderDetail.from_json(order_json()), None)
        self.assertIs(self.dialog.screenStackedWidget.currentWidget(), self.dialog.listScreenPage)
        self.assertIsNone(self.controller._detail)

    def test_401_clears_all_views_and_does_not_retry(self) -> None:
        self.load_page()
        self.controller.open_order(order_json()["publicOrderId"])
        count = len(self.manager.tasks)
        self.manager.finish(failure=error(401))
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listAuthPage)
        message = self.dialog.authConfigLabel.text()
        self.assertIn("Sign Out", message)
        self.assertIn("Sign In", message)
        self.assertEqual(len(self.manager.tasks), count)

    def test_request_and_unavailable_order_errors(self):
        for status in (400, 500, 0):
            self.controller.refresh_orders()
            self.manager.finish(failure=error(status))
            self.assertIs(self.dialog.listStackedWidget.currentWidget(), self.dialog.listErrorPage)
            self.assertNotIn("SENSITIVE", self.dialog.listErrorMessageLabel.text())
        self.controller.open_order(order_json()["publicOrderId"])
        self.manager.finish(failure=error(404))
        self.assertEqual(self.dialog.detailErrorMessageLabel.text(), "This order is unavailable.")

    def test_tracking_unavailable_message_is_shown_in_order_details(self):
        self.open_detail()
        self.assertEqual(
            self.dialog.trackingGroupBox.title().replace("&&", "&"), "Shipping & Tracking"
        )
        self.assertEqual(
            self.dialog.trackingUnavailableLabel.text(),
            "Tracking information is not available yet.",
        )
        self.assertTrue(self.dialog.trackingGroupBox.isVisible())
        self.assertTrue(self.dialog.trackingUnavailableLabel.wordWrap())

    def test_absent_preview_leaves_order_visible(self):
        self.open_detail()
        self.assertIs(
            self.dialog.mockupOuterStackedWidget.currentWidget(), self.dialog.mockupAbsentPage
        )
        self.assertIs(
            self.dialog.detailStackedWidget.currentWidget(), self.dialog.detailContentPage
        )

    def test_expired_url_refetch_is_bounded(self):
        self.open_detail(mockup=preview(expired=True))
        self.assertTrue(self.controller._auto_refreshed)
        count = len(self.manager.tasks)
        self.manager.finish(models.OrderDetail.from_json(order_json(mockup=preview(expired=True))))
        self.assertEqual(len(self.manager.tasks), count)
        self.assertIs(self.dialog.mockupStackedWidget.currentWidget(), self.dialog.mockupErrorPage)
        self.assertEqual(self.dialog.totalValueLabel.text(), "USD 58.00")
        self.controller.refresh_preview()
        self.manager.finish(models.OrderDetail.from_json(order_json(mockup=preview(expired=True))))
        self.assertTrue(self.dialog.mockupRefreshButton.isHidden())
        count = len(self.manager.tasks)
        self.controller.refresh_preview()
        self.assertEqual(len(self.manager.tasks), count)

    def test_image_failure_success_auth_free_and_close_cleanup(self):
        image = QImage(40, 20, QImage.Format.Format_RGB32)
        image.fill(QColor("green"))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "JPEG")
        failed = ImageReply(failed=True)
        success = ImageReply(bytes(buffer.data()))
        network = Mock()
        network.get.side_effect = [failed, success]
        self.controller._network = network
        self.open_detail(mockup=preview())
        request = network.get.call_args.args[0]
        self.assertFalse(request.hasRawHeader(b"Authorization"))
        self.assertFalse(request.hasRawHeader(b"apikey"))
        failed.finished.emit()
        self.assertEqual(self.dialog.totalValueLabel.text(), "USD 58.00")
        self.controller.refresh_preview()
        self.manager.finish(models.OrderDetail.from_json(order_json(mockup=preview())))
        success.finished.emit()
        self.assertIsNotNone(self.dialog._pixmap)
        self.dialog.resize(480, 520)
        APP.processEvents()
        self.dialog.close()
        self.assertIsNone(self.dialog._pixmap)
        self.assertEqual(self.dialog.totalValueLabel.text(), "")
        self.assertFalse(self.controller._preview_timeout.isActive())

    def test_close_aborts_download_and_stale_details_cannot_repopulate(self):
        reply = ImageReply()
        self.controller._network = Mock()
        self.controller._network.get.return_value = reply
        self.open_detail(mockup=preview())
        self.dialog.close()
        self.assertTrue(reply.aborted)
        self.assertEqual(self.dialog.orders_model.orders, [])
        self.assertIsNone(self.dialog._pixmap)


class ConfigurationTests(unittest.TestCase):
    def test_invalid_backend_origins_are_rejected(self) -> None:
        config = importlib.import_module("atlaspress_test.core.config.config")
        for url in (
            "https://example.test:invalid",
            "https://example.test:65536",
            "https://bad host.test",
            "https://exam\nple.test",
            "https://exa\u200dmple.test",
            "https://example.test?",
            "https://example.test#",
            "http://example.test",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                config.parse_backend_config(
                    {"supabase": {"baseUrl": url, "publishableKey": "sb_publishable_example"}}
                )

    def test_https_and_loopback_http_backend_origins_are_accepted(self) -> None:
        config = importlib.import_module("atlaspress_test.core.config.config")
        for url in (
            "https://example.test",
            "https://xn--bcher-kva.example",
            "http://localhost",
            "http://127.0.0.1:54321",
            "http://127.0.0.2:54321",
            "http://[::1]:54321",
            "http://[0:0:0:0:0:0:0:1]:54321",
        ):
            with self.subTest(url=url):
                result = config.parse_backend_config(
                    {
                        "supabase": {
                            "baseUrl": f" {url}/ ",
                            "publishableKey": "sb_publishable_example",
                        }
                    }
                )
                self.assertEqual(result.base_url, url)

    def test_malformed_backend_config_documents_are_rejected(self) -> None:
        config = importlib.import_module("atlaspress_test.core.config.config")
        documents: tuple[object, ...] = (
            None,
            {},
            {"supabase": []},
            {"supabase": {"baseUrl": 42, "publishableKey": "sb_publishable_example"}},
            {"supabase": {"baseUrl": "https://example.test", "publishableKey": None}},
        )
        for document in documents:
            with self.subTest(document=document), self.assertRaises(ValueError):
                config.parse_backend_config(document)

    def test_server_keys_are_rejected(self):
        config = importlib.import_module("atlaspress_test.core.config.config")
        for token in (
            "sb_secret_example",
            "header.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.signature",
        ):
            with self.subTest(token_type=token.split(".")[0]), self.assertRaises(ValueError):
                config.parse_backend_config(
                    {"supabase": {"baseUrl": "http://localhost", "publishableKey": token}}
                )


class UnpaidQuoteTests(unittest.TestCase):
    def setUp(self) -> None:
        module = importlib.import_module("atlaspress_test.core.checkout.checkout_repository")
        self.client = Mock()
        self.repository = module.CheckoutRepository(self.client)

    def test_lists_saved_quotes_and_reopens_the_observed_session(self) -> None:
        quote_id = "00000000-0000-4000-8000-000000000001"
        session_id = "cs_test_existing"
        entry = {
            "quoteId": quote_id,
            "productName": "Poster",
            "quantity": 1,
            "destination": "Toronto",
            "currency": "USD",
            "totals": {"total": 49.93},
            "expiresAt": "2028-01-02T15:30:00Z",
            "status": "OPEN",
            "stripeSessionId": session_id,
        }
        self.client.get.return_value.content_json.return_value = {"quotes": [entry]}
        self.client.post.return_value.content_json.return_value = {
            "checkoutUrl": "https://checkout.stripe.com/example",
            "stripeSessionId": session_id,
            "expiresAt": entry["expiresAt"],
            "totals": {"itemSubtotal": 38.5, "shipping": 5.69, "tax": 5.74, "total": 49.93},
        }

        quotes, error = self.repository.list_unpaid_quotes()
        self.assertIsNone(error)
        self.assertEqual(quotes[0].expires_at.utcoffset(), timedelta(0))
        reopened = self.repository.create_checkout(
            quotes[0].quote_id, session_id=quotes[0].stripe_session_id
        )

        self.assertEqual(reopened.checkout.stripe_session_id, session_id)
        self.client.post.assert_called_once_with(
            endpoint="/functions/v1/checkout",
            payload={"quoteId": quote_id, "stripeSessionId": session_id},
            feedback=None,
        )

    def test_unpaid_quote_uses_the_order_list_card_and_its_own_details(self) -> None:
        checkout_models = importlib.import_module("atlaspress_test.core.checkout.models")
        quote = checkout_models.UnpaidQuote(
            quote_id="00000000-0000-4000-8000-000000000009",
            product_name="Canvas",
            quantity=1,
            destination="Ottawa",
            currency="USD",
            total=49.93,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=20),
            status=checkout_models.UnpaidQuoteStatus.OPEN,
            stripe_session_id="cs_test_9",
        )
        dialog = controller_module.OrderHistoryDialog()
        self.addCleanup(dialog.deleteLater)
        paid = models.OrderSummary.from_json(order_json())
        model = dialog.orders_model
        model.append_orders([paid])
        model.set_unpaid_quotes([quote])

        quote_index, order_index = model.index(0, 0), model.index(1, 0)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 650, 120)
        delegate = dialog.ordersListView.itemDelegate()
        self.assertEqual(
            delegate.sizeHint(option, quote_index), delegate.sizeHint(option, order_index)
        )
        self.assertEqual(
            quote_index.data(Qt.ItemDataRole.AccessibleTextRole),
            "Awaiting payment\nCanvas · Qty 1\nUSD 49.93",
        )
        self.assertEqual(
            order_index.data(Qt.ItemDataRole.AccessibleTextRole), "Paid\nPoster · Qty 1\nUSD 58.00"
        )
        self.assertIn("Expires", quote_index.data(Qt.ItemDataRole.ToolTipRole))
        self.assertIn("Placed", order_index.data(Qt.ItemDataRole.ToolTipRole))
        self.assertEqual(order_index.data(Qt.ItemDataRole.UserRole), paid.public_order_id)

        unpaid_selected, paid_selected = Mock(), Mock()
        dialog.unpaid_quote_selected.connect(unpaid_selected)
        dialog.order_selected.connect(paid_selected)
        dialog.ordersListView.activated.emit(quote_index)
        dialog.ordersListView.activated.emit(order_index)

        unpaid_selected.assert_called_once_with(quote)
        paid_selected.assert_called_once_with(paid.public_order_id)

        dialog.show_preview(QPixmap(16, 16))
        self.assertFalse(dialog.previewDisclaimerLabel.isHidden())
        dialog.show_unpaid_detail(quote, other_open=False)
        self.assertTrue(dialog.previewDisclaimerLabel.isHidden())
        self.assertIn("Expires", dialog.placedDateLabel.text())
        self.assertIn("Ships to Ottawa", dialog.productDetailLabel.text())

        replacement = models.OrderSummary.from_json(order_json(2))
        model.update_orders([replacement], replace=True)
        self.assertEqual(
            model.index(1, 0).data(Qt.ItemDataRole.UserRole), replacement.public_order_id
        )
        model.set_unpaid_quotes([])
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(
            model.index(0, 0).data(Qt.ItemDataRole.UserRole), replacement.public_order_id
        )

    def test_cancellation_targets_the_session_shown_in_the_details(self) -> None:
        self.client.post.return_value.content_json.return_value = {"status": "CANCELLED"}

        result, error = self.repository.cancel_checkout("quote-id", "cs_test_earlier")

        self.assertIsNone(error)
        self.assertEqual(result, "CANCELLED")
        self.client.post.assert_called_once_with(
            endpoint="/functions/v1/checkout/quote-id/cancel",
            payload={"stripeSessionId": "cs_test_earlier"},
            feedback=None,
        )


if __name__ == "__main__":
    unittest.main()
