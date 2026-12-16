"""Authentication checks run offline, including a restart with a real QGIS auth database."""

import importlib
import json
import os
import subprocess  # nosec B404 - launches this test file in a fresh QGIS process
import sys
import tempfile
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import monotonic
from unittest.mock import Mock, call, patch

from qgis.core import QgsApplication, QgsBlockingNetworkRequest, QgsFeedback
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal, pyqtSlot
from qgis.PyQt.QtNetwork import QNetworkReply
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QDialog, QMainWindow, QMenu

root = Path(__file__).resolve().parents[1]
package = types.ModuleType("atlaspress_test")
package.__path__ = [str(root)]
sys.modules.setdefault("atlaspress_test", package)
plugin_module = importlib.import_module("atlaspress_test.atlas_press")
config = importlib.import_module("atlaspress_test.core.config.config")
auth_access = importlib.import_module("atlaspress_test.core.auth.access")
auth_repo = importlib.import_module("atlaspress_test.core.auth.repository")
auth_session = importlib.import_module("atlaspress_test.core.auth.session")
auth_storage = importlib.import_module("atlaspress_test.core.auth.storage")
http = importlib.import_module("atlaspress_test.core.config.http_client")
services = importlib.import_module("atlaspress_test.core.services")
dialog_module = importlib.import_module("atlaspress_test.ui.auth.sign_in_dialog")
checkout_dialog_module = importlib.import_module("atlaspress_test.ui.checkout.checkout_dialog")
checkout_monitor_module = importlib.import_module(
    "atlaspress_test.core.checkout.checkout_status_monitor"
)
layout_module = importlib.import_module("atlaspress_test.controllers.layout_designer_controller")
mockup_monitor_module = importlib.import_module(
    "atlaspress_test.core.mockup.mockup_preview_monitor"
)
product_dialog_module = importlib.import_module(
    "atlaspress_test.ui.product.product_selection_dialog"
)
upload_task_module = importlib.import_module("atlaspress_test.core.assets.tasks.upload_file_task")
quote_dialog_module = importlib.import_module("atlaspress_test.ui.quote.quote_dialog")
shipping_dialog_module = importlib.import_module(
    "atlaspress_test.ui.shipping.shipping_address_dialog"
)

BASE_URL = "http://127.0.0.1:54321"
QUOTE_ID = "12000000-0000-4000-8000-000000000001"
check = unittest.TestCase()


def session_data(number):
    return {
        "access_token": f"fake-access-{number}",
        "refresh_token": f"fake-refresh-{number}",
        "expires_in": 120,
    }


class Reply(QObject):
    finished = pyqtSignal()

    def __init__(self, status, payload, network_error=QNetworkReply.NetworkError.NoError):
        super().__init__()
        self.status = status
        self.payload = payload
        self._network_error = network_error
        QTimer.singleShot(0, self.finished.emit)

    def readAll(self):
        return json.dumps(self.payload).encode()

    def attribute(self, key):
        return self.status

    def error(self):
        return self._network_error

    def abort(self):
        self.finished.emit()


class BlockingReply:
    def __init__(self, payload, status=200):
        self._payload = payload
        self._status = status

    def errorString(self):
        return ""

    def attribute(self, key):
        return self._status

    def content(self):
        return json.dumps(self._payload).encode()


class FakeAuthNetwork:
    def __init__(self, refresh_from=1, refresh_status=200):
        self.requests = []
        self.refresh_from = refresh_from
        self.refresh_status = refresh_status

    def post(self, request, body):
        url = request.url()
        payload = json.loads(bytes(body))
        self.requests.append((url, payload, request))
        match url.path():
            case "/auth/v1/otp":
                return Reply(200, {})
            case "/auth/v1/verify":
                if payload["token"] != "123456":
                    return Reply(403, {"error_code": "otp_expired"})
                return Reply(200, session_data(1))
            case "/auth/v1/token":
                check.assertEqual(payload["refresh_token"], f"fake-refresh-{self.refresh_from}")
                if self.refresh_status != 200:
                    return Reply(self.refresh_status, {})
                self.refresh_from += 1
                return Reply(200, session_data(self.refresh_from))
            case "/auth/v1/logout":
                return Reply(204, {})
            case _:
                raise AssertionError(f"Unexpected request to {url.path()}")


def wait_until(condition, timeout=3000):
    end = monotonic() + timeout / 1000
    while not condition() and monotonic() < end:
        QTest.qWait(5)
    if not condition():
        raise AssertionError("Timed out waiting for QGIS")


def run_profile_step(phase, profile):
    # The host QGIS bindings, GUI objects, master password, database and task manager
    # are real. Both Supabase Auth and the feature's blocking HTTP requests are mocked.
    app = QgsApplication([], False, profile)
    QgsApplication.setAuthDatabaseDirPath(profile)
    app.initQgis()
    manager = QgsApplication.authManager()
    if phase != "sign-out-locked":
        check.assertTrue(manager.setMasterPassword("test-only-master-value", True))
    window = QMainWindow()
    web_menu = QMenu(window)
    menu = web_menu.addMenu("Atlas Press")
    iface = Mock()
    iface.mainWindow.return_value = window
    iface.webMenu.return_value = web_menu
    iface.addPluginToWebMenu.side_effect = lambda name, action: menu.addAction(action)
    network = FakeAuthNetwork(refresh_status=503 if phase == "sign-out-offline" else 200)
    storage = auth_storage.SessionStorage(BASE_URL)
    paths = []
    order_tokens = []

    def mock_get(endpoint, request, feedback=None):
        path = request.url().path()
        token = bytes(request.rawHeader(b"Authorization"))
        paths.append(path)
        if path == "/functions/v1/orders":
            order_tokens.append(token)
            if len(order_tokens) == 1:
                endpoint.reply.return_value = BlockingReply({"error": "Unauthorized"}, status=401)
                return QgsBlockingNetworkRequest.NetworkError
            payload = {"orders": [], "nextCursor": None}
        elif path == "/functions/v1/checkout/unpaid":
            check.assertEqual(token, b"Bearer fake-access-3")
            payload = {"quotes": []}
        elif path == f"/functions/v1/checkout/{QUOTE_ID}/status":
            check.assertEqual(token, b"Bearer fake-access-3")
            payload = {
                "quoteId": QUOTE_ID,
                "status": "PENDING",
                "expiresAt": "2027-01-01T00:00:00Z",
            }
        else:
            raise AssertionError(path)
        endpoint.reply.return_value = BlockingReply(payload)
        return QgsBlockingNetworkRequest.NoError

    def mock_post(endpoint, request, body):
        check.assertEqual(request.url().path(), "/functions/v1/checkout")
        check.assertEqual(bytes(request.rawHeader(b"Authorization")), b"Bearer fake-access-3")
        check.assertEqual(json.loads(bytes(body)), {"quoteId": QUOTE_ID})
        paths.append(request.url().path())
        endpoint.reply.return_value = BlockingReply(
            {
                "checkoutUrl": "https://checkout.stripe.com/example",
                "stripeSessionId": "mock-stripe-session",
                "expiresAt": "2027-01-01T00:00:00Z",
                "totals": {"itemSubtotal": 10, "shipping": 5, "tax": 1, "total": 16},
            }
        )
        return QgsBlockingNetworkRequest.NoError

    with (
        patch.object(
            plugin_module,
            "load_backend_config",
            return_value=config.BackendConfig(BASE_URL, "sb_publishable_test_public"),
        ),
        patch.object(
            services,
            "AuthRepository",
            side_effect=lambda url, key: (auth_repo.AuthRepository(url, key, network=network)),
        ),
    ):
        plugin = plugin_module.AtlasPress(iface)
        plugin.initGui()

    try:
        actions = {action.text(): action for action in menu.actions()}
        if phase == "sign-in":
            check.assertFalse(actions["My Orders"].isEnabled())
            actions["Sign In"].trigger()
            dialog = window.findChild(dialog_module.SignInDialog)
            finished = Mock()
            dialog.finished.connect(finished)
            dialog.emailEdit.setText("tester@example.test")
            dialog.sendButton.click()
            wait_until(dialog.codeEdit.isEnabled)
            dialog.codeEdit.setText("123456")
            dialog.signInButton.click()
            wait_until(actions["My Orders"].isEnabled)
            finished.assert_called_once()
            check.assertEqual(
                network.requests[0][1], {"email": "tester@example.test", "create_user": False}
            )
        elif phase == "signed-out":
            QTest.qWait(30)
            check.assertFalse(plugin._order_history_controller.action.isEnabled())
            check.assertEqual(network.requests, [])
            check.assertFalse(manager.existsAuthSetting(storage._key))
        elif phase in {"sign-out-locked", "sign-out-offline"}:
            wait_until(actions["Sign In"].isEnabled)
            check.assertTrue(storage.has_session())
            check.assertFalse(actions["My Orders"].isEnabled())
            check.assertTrue(actions["Sign Out"].isEnabled())
            actions["Sign Out"].trigger()
            check.assertFalse(actions["Sign Out"].isEnabled())
            check.assertTrue(actions["Sign In"].isEnabled())
            check.assertFalse(manager.existsAuthSetting(storage._key))
            expected_paths = [] if phase == "sign-out-locked" else ["/auth/v1/token"]
            check.assertEqual([url.path() for url, _, _ in network.requests], expected_paths)
        else:
            wait_until(plugin._order_history_controller.action.isEnabled)
            check.assertEqual(network.requests[0][0].query(), "grant_type=refresh_token")
            check.assertEqual(storage.load(), "fake-refresh-2")
            with patch.object(http, "QgsBlockingNetworkRequest") as blocking:
                blocking.NoError = QgsBlockingNetworkRequest.NoError
                blocking.NetworkError = QgsBlockingNetworkRequest.NetworkError
                blocking.return_value.get.side_effect = lambda request, *args: mock_get(
                    blocking.return_value, request, *args[1:]
                )
                blocking.return_value.post.side_effect = lambda request, body: mock_post(
                    blocking.return_value, request, body
                )
                orders = plugin._order_history_controller
                orders.action.trigger()
                wait_until(
                    lambda: orders._dialog.listStackedWidget.currentWidget()
                    is orders._dialog.listEmptyPage
                )
                check.assertEqual(order_tokens, [b"Bearer fake-access-2", b"Bearer fake-access-3"])
                check.assertEqual(storage.load(), "fake-refresh-3")
                wait_until(lambda: orders._checkout_task is None)
                checkout = plugin._services.checkout_service.create_checkout(QUOTE_ID)
                check.assertEqual(checkout.stripe_session_id, "mock-stripe-session")
                status = plugin._services.checkout_service.get_checkout_status(QUOTE_ID)
                check.assertEqual(status.quote_id, QUOTE_ID)
                check.assertEqual(
                    paths,
                    [
                        "/functions/v1/orders",
                        "/functions/v1/orders",
                        "/functions/v1/checkout/unpaid",
                        "/functions/v1/checkout",
                        f"/functions/v1/checkout/{QUOTE_ID}/status",
                    ],
                )
            actions["Sign Out"].trigger()
            check.assertFalse(orders.action.isEnabled())
            check.assertFalse(orders._dialog.isVisible())
            check.assertFalse(storage.has_session())
            check.assertFalse(manager.existsAuthSetting(storage._key))
            logout_url, _, request = network.requests[-1]
            check.assertEqual(logout_url.query(), "scope=local")
            check.assertEqual(bytes(request.rawHeader(b"Authorization")), b"Bearer fake-access-3")
            QTest.qWait(10)
    finally:
        plugin.unload()
        window.close()
        QTest.qWait(10)


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def new_session(self):
        network = FakeAuthNetwork()
        storage = Mock()
        storage.unlock.return_value = True
        storage.save.return_value = True
        storage.has_session.return_value = False
        return (
            auth_session.AtlasPressSession(
                auth_repo.AuthRepository(BASE_URL, "sb_publishable_test_public", network=network),
                storage,
            ),
            network,
            storage,
        )

    def test_shared_auth_database_keeps_sessions_separate_by_profile(self) -> None:
        manager, entries = self.storage_database()
        settings_a = self.profile_settings()
        settings_b = self.profile_settings()
        with patch.object(QgsApplication, "qgisSettingsDirPath", return_value="/profiles/a"):
            storage_a = auth_storage.SessionStorage(BASE_URL, manager, settings_a)
        with patch.object(QgsApplication, "qgisSettingsDirPath", return_value="/profiles/b"):
            storage_b = auth_storage.SessionStorage(BASE_URL, manager, settings_b)

        entries[f"atlaspress/session/{BASE_URL}"] = "unknown-profile-token"
        self.assertFalse(storage_a.has_session())
        self.assertFalse(storage_b.has_session())
        self.assertTrue(storage_a.save("profile-a-token"))
        self.assertFalse(storage_b.has_session())
        self.assertTrue(storage_b.save("profile-b-token"))
        self.assertTrue(storage_b.clear())
        self.assertEqual(storage_a.load(), "profile-a-token")
        self.assertEqual(entries[f"atlaspress/session/{BASE_URL}"], "unknown-profile-token")

    def test_equivalent_backend_urls_can_restore_and_clear_the_same_session(self) -> None:
        manager, _ = self.storage_database()
        settings = self.profile_settings()
        with patch.object(QgsApplication, "qgisSettingsDirPath", return_value="/profiles/a"):
            original = auth_storage.SessionStorage("https://EXAMPLE.test:443/", manager, settings)
            canonical = auth_storage.SessionStorage("https://example.test", manager, settings)

        self.assertTrue(original.save("saved-token"))
        self.assertEqual(canonical.load(), "saved-token")
        self.assertTrue(canonical.clear())
        self.assertFalse(original.has_session())

    def test_legacy_entries_without_profile_owner_require_sign_in(self) -> None:
        manager, entries = self.storage_database()
        settings = self.profile_settings()
        legacy_url = "https://EXAMPLE.test:443"
        legacy_key = f"atlaspress/session/{legacy_url}"
        entries[legacy_key] = "old-refresh-token"
        with patch.object(QgsApplication, "qgisSettingsDirPath", return_value="/profiles/a"):
            original = auth_storage.SessionStorage(legacy_url, manager, settings)
            canonical = auth_storage.SessionStorage("https://example.test", manager, settings)

        self.assertFalse(original.has_session())
        self.assertIsNone(original.load())
        self.assertTrue(original.save("new-refresh-token"))
        self.assertEqual(canonical.load(), "new-refresh-token")
        self.assertTrue(canonical.clear())
        self.assertFalse(original.has_session())
        self.assertEqual(entries[legacy_key], "old-refresh-token")

    def test_failed_storage_deletion_blocks_restore_in_fresh_instance(self) -> None:
        manager, entries = self.storage_database()
        settings = self.profile_settings()
        with patch.object(QgsApplication, "qgisSettingsDirPath", return_value="/profiles/a"):
            storage = auth_storage.SessionStorage(BASE_URL, manager, settings)
            self.assertTrue(storage.save("saved-token"))
            manager.removeAuthSetting.side_effect = None
            manager.removeAuthSetting.return_value = False
            settings.sync.reset_mock()

            self.assertFalse(storage.clear())
            settings.sync.assert_called_once_with()
            self.assertEqual(list(entries.values()), ["saved-token"])
            reopened = auth_storage.SessionStorage(BASE_URL, manager, settings)
            self.assertFalse(reopened.has_session())
            self.assertFalse(reopened.load())

    @staticmethod
    def storage_database() -> tuple[Mock, dict[str, str]]:
        entries: dict[str, str] = {}
        manager = Mock()
        manager.isDisabled.return_value = False
        manager.existsAuthSetting.side_effect = lambda key: key in entries
        manager.authSetting.side_effect = lambda key, default, _decrypt: entries.get(key, default)

        def store(key: str, token: str, encrypt: bool) -> bool:
            check.assertTrue(encrypt)
            entries[key] = token
            return True

        manager.storeAuthSetting.side_effect = store
        manager.removeAuthSetting.side_effect = lambda key: entries.pop(key, None) is not None
        return manager, entries

    @staticmethod
    def profile_settings() -> Mock:
        values: dict[str, object] = {}
        settings = Mock()
        settings.value.side_effect = lambda key, default, type: values.get(key, default)
        settings.setValue.side_effect = values.__setitem__
        settings.remove.side_effect = lambda key: values.pop(key, None)
        return settings

    def test_sign_in_restart_and_open_my_orders_then_checkout(self):
        self.run_profile_steps("sign-in", "restart", "signed-out")

    def test_checkout_creation_cancelled_externally_can_be_retried(self) -> None:
        state = Mock()
        state.quote.quote_id = QUOTE_ID
        with patch.object(checkout_dialog_module, "QgsApplication") as qgis:
            manager = qgis.taskManager.return_value
            dialog = checkout_dialog_module.CheckoutDialog(Mock(), state)
            self.addCleanup(dialog.close)
            dialog.show()
            task = manager.addTask.call_args.args[0]
            task.cancel()
            task.finished(False)
            task.taskTerminated.emit()

            self.assertIsNone(dialog._checkout_task)
            self.assertIs(dialog.checkoutStackedWidget.currentWidget(), dialog.checkoutErrorPage)
            self.assertTrue(dialog._close_button.isEnabled())
            self.assertTrue(dialog._action_button.isVisible())
            dialog._action_button.click()
            self.assertIsNot(manager.addTask.call_args.args[0], task)

    def test_checkout_close_stops_loading_and_ignores_task_termination(self) -> None:
        state = Mock()
        state.quote.quote_id = QUOTE_ID
        with patch.object(checkout_dialog_module, "QgsApplication") as qgis:
            dialog = checkout_dialog_module.CheckoutDialog(Mock(), state)
            self.addCleanup(dialog.close)
            dialog.show()
            task = qgis.taskManager.return_value.addTask.call_args.args[0]
            cancel = task.cancel

            def cancel_and_terminate() -> None:
                cancel()
                task.taskTerminated.emit()

            with patch.object(task, "cancel", side_effect=cancel_and_terminate):
                dialog.done(QDialog.DialogCode.Rejected)

        self.assertTrue(task.isCanceled())
        self.assertIsNone(dialog._checkout_task)
        self.assertFalse(dialog._spinner._timer.isActive())
        self.assertFalse(dialog.isVisible())
        self.assertIs(dialog.checkoutStackedWidget.currentWidget(), dialog.checkoutLoadingPage)

    def test_checkout_status_401_guides_user_back_to_existing_payment(self) -> None:
        dialog = checkout_dialog_module.CheckoutDialog(Mock(), Mock(quote=None))
        self.addCleanup(dialog.done, QDialog.DialogCode.Rejected)
        dialog.show()
        dialog._show_payment_status(checkout_dialog_module.CheckoutStatus.PENDING)
        monitor = dialog._status_monitor

        with patch.object(checkout_monitor_module, "QgsApplication"):
            monitor.start(QUOTE_ID)
        monitor._on_status_result(
            monitor._generation,
            False,
            None,
            checkout_dialog_module.HttpResponseError(401, "Unauthorized", []),
        )

        self.assertFalse(monitor.is_active)
        self.assertTrue(dialog.browser_checkout_open)
        self.assertFalse(dialog._action_button.isVisible())
        message = dialog.checkoutErrorMessageLabel.text()
        for instruction in ("Stripe tab", "Sign Out", "Sign In", "My Orders"):
            self.assertIn(instruction, message)
        self.assertNotIn("restart", message.lower())

    def test_product_dialog_allows_retry_after_external_upload_cancellation(self) -> None:
        dialog = product_dialog_module.ProductDialog(Mock(), Mock(), Mock(), Mock(), Mock())
        self.addCleanup(dialog.reject)
        with (
            patch.object(product_dialog_module, "QgsApplication") as application,
            patch.object(dialog, "_load_products"),
        ):
            add_task = application.taskManager.return_value.addTask
            dialog.show()
            wait_until(lambda: add_task.called)
            task = add_task.call_args.args[0]
            task.cancel()
            task.finished(False)
            self.assertTrue(dialog.mapUploadRetryButton.isVisible())
            self.assertIn("cancelled", dialog.mapUploadStatusLabel.text())

            dialog.mapUploadRetryButton.click()
            wait_until(lambda: add_task.call_count == 2)

    def test_upload_failure_omits_signed_url_from_logs(self) -> None:
        signed_url = "https://storage.test/map.jpg?token=synthetic"
        asset_service = Mock()
        asset_service.upload_export.side_effect = ValueError(f"Upload rejected: {signed_url}")
        task = upload_task_module.UploadFileTask(asset_service, Mock(), Mock())

        with patch.object(upload_task_module, "QgsMessageLog") as log:
            self.assertFalse(task.run())

        log.logMessage.assert_called_once()
        self.assertNotIn(signed_url, log.logMessage.call_args.args[0])

    def test_external_country_load_cancellation_allows_retry(self) -> None:
        access = auth_access.SessionAccess(Mock())
        self.addCleanup(access.close)
        shipping = services.create_core_services(BASE_URL, access).shipping_service
        with patch.object(shipping_dialog_module, "QgsApplication") as application:
            dialog = shipping_dialog_module.ShippingAddressDialog(shipping, Mock(), Mock())
            self.addCleanup(dialog.reject)
            dialog.show()
            add_task = application.taskManager.return_value.addTask
            task = add_task.call_args.args[0]

            task.cancel()
            task.finished(False)
            self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.dialogErrorPage)
            self.assertIn("cancelled", dialog.dialogErrorTitleLabel.text())

            dialog.dialogRetryButton.click()
            self.assertEqual(add_task.call_count, 2)
            retry = add_task.call_args.args[0]
            task.finished(False)
            self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.dialogLoadingPage)
            with patch.object(shipping, "get_countries", return_value=[]):
                retry.finished(retry.run())
            self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.dialogFormPage)

    def test_cancelled_mockup_can_be_retried_without_updating_preview(self) -> None:
        for result in (False, True):
            with self.subTest(completed_before_cancellation=result):
                service = Mock()
                service.create_mockup.return_value = Mock(
                    status=mockup_monitor_module.MockupStatus.READY
                )
                monitor = mockup_monitor_module.MockupPreviewMonitor(service)
                self.addCleanup(monitor.stop)
                updated = Mock()
                failed = Mock()
                monitor.updated.connect(updated)
                monitor.failed.connect(failed)

                with patch.object(mockup_monitor_module, "QgsApplication") as application:
                    add_task = application.taskManager.return_value.addTask
                    monitor.start("asset-id", "product-id")
                    monitor.refresh()
                    task = add_task.call_args.args[0]
                    if result:
                        self.assertTrue(task.run())
                    task.cancel()
                    task.finished(result)

                    updated.assert_not_called()
                    failed.assert_called_once()
                    self.assertIn("cancelled", failed.call_args.args[0].message)
                    monitor.retry()
                    self.assertEqual(add_task.call_count, 2)

    def test_quote_task_cancelled_externally_can_be_retried(self) -> None:
        for update_shipping in (False, True):
            with self.subTest(update_shipping=update_shipping):
                service = Mock()
                state = Mock()
                state.to_quote_payload.return_value = {"assetId": "fake-asset"}
                with patch.object(quote_dialog_module, "QgsApplication") as qgis:
                    manager = qgis.taskManager.return_value
                    dialog = quote_dialog_module.QuoteDialog(service, state, Mock(), Mock(), Mock())
                    self.addCleanup(dialog.close)
                    dialog.show()
                    task = manager.addTask.call_args.args[0]
                    if update_shipping:
                        task.finished(False)
                        dialog._current_quote = Mock(quote_id="fake-quote")
                        dialog._request_shipping_option_update("fake-shipping")
                        task = manager.addTask.call_args.args[0]

                    task.cancel()
                    task.finished(False)
                    task.taskTerminated.emit()

                    self.assertIsNone(dialog._quote_task)
                    self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.quoteErrorPage)
                    self.assertTrue(dialog.quoteRetryButton.isVisible())
                    dialog.quoteRetryButton.click()
                    retry = manager.addTask.call_args.args[0]
                    self.assertIsNot(retry, task)
                    self.assertTrue(retry.run())
                    if update_shipping:
                        self.assertEqual(
                            service.update_shipping_option.call_args.args,
                            ("fake-quote", "fake-shipping"),
                        )
                    else:
                        self.assertEqual(
                            service.create_quote.call_args.args, ({"assetId": "fake-asset"},)
                        )

    def test_quote_task_termination_during_dialog_close_skips_error_view(self) -> None:
        state = Mock()
        state.to_quote_payload.return_value = {}
        with patch.object(quote_dialog_module, "QgsApplication") as qgis:
            dialog = quote_dialog_module.QuoteDialog(Mock(), state, Mock(), Mock(), Mock())
            self.addCleanup(dialog.close)
            dialog.show()
            task = qgis.taskManager.return_value.addTask.call_args.args[0]
            cancel = task.cancel

            def cancel_and_terminate() -> None:
                cancel()
                task.taskTerminated.emit()

            with patch.object(task, "cancel", side_effect=cancel_and_terminate):
                dialog.done(QDialog.DialogCode.Rejected)

        self.assertTrue(task.isCanceled())
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(dialog._quote_task)
        self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.quoteLoadingPage)

    def test_export_raises_pending_checkout_and_sign_out_closes_it(self) -> None:
        for minimized in (False, True):
            with self.subTest(minimized=minimized):
                designer = QObject()
                controller = layout_module.LayoutDesignerController(designer, Mock())
                checkout = Mock(spec=layout_module.CheckoutDialog)
                checkout.browser_checkout_open = True
                checkout.isVisible.return_value = True
                checkout.isMinimized.return_value = minimized
                controller._checkout_dialog = checkout

                with (
                    patch.object(
                        controller, "_validate_designer_layout", return_value=True
                    ) as validate,
                    patch.object(layout_module, "ProductDialog") as product_dialog,
                ):
                    controller._atlas_press_action.trigger()

                checkout.raise_.assert_called_once_with()
                checkout.activateWindow.assert_called_once_with()
                self.assertEqual(checkout.showNormal.call_count, int(minimized))
                checkout.done.assert_not_called()
                product_dialog.assert_not_called()
                validate.assert_not_called()
                self.assertTrue(controller.checkout_opened)

                controller.set_session(None)
                checkout.done.assert_called_once_with(QDialog.DialogCode.Rejected)
                checkout.deleteLater.assert_called_once_with()
                self.assertFalse(controller.checkout_opened)
                self.assertFalse(controller._atlas_press_action.isEnabled())

    def test_export_can_restart_after_pending_checkout_view_was_closed(self) -> None:
        designer = QObject()
        controller = layout_module.LayoutDesignerController(designer, Mock())
        checkout = Mock(spec=layout_module.CheckoutDialog)
        checkout.browser_checkout_open = True
        checkout.isVisible.return_value = False
        controller._checkout_dialog = checkout

        with (
            patch.object(controller, "_validate_designer_layout", return_value=True),
            patch.object(layout_module, "ProductDialog") as product_dialog,
        ):
            controller._atlas_press_action.trigger()

        checkout.raise_.assert_not_called()
        product_dialog.return_value.show.assert_called_once_with()

    def test_can_sign_out_when_saved_session_cannot_be_restored(self):
        for blocked_phase in ("sign-out-locked", "sign-out-offline"):
            with self.subTest(blocked_phase=blocked_phase):
                self.run_profile_steps("sign-in", blocked_phase, "signed-out")

    def test_invalid_manual_restore_disables_sign_out_while_sign_in_stays_open(self) -> None:
        session, network, storage = self.new_session()
        network.refresh_status = 401
        storage.has_session.side_effect = lambda: not storage.clear.called
        storage.unlock.side_effect = [False, True]
        storage.load.return_value = "fake-refresh-1"
        window = QMainWindow()
        self.addCleanup(window.close)
        iface = Mock()
        iface.mainWindow.return_value = window
        controller = plugin_module.AuthenticationController(
            iface, session, Mock(return_value=False)
        )
        self.addCleanup(controller.stop)

        controller.start()
        self.assertTrue(controller.sign_out_action.isEnabled())
        controller.sign_in_action.trigger()
        dialog = window.findChild(dialog_module.SignInDialog)
        self.assertIsNotNone(dialog)
        wait_until(dialog.emailEdit.isEnabled)

        self.assertTrue(dialog.isVisible())
        self.assertTrue(controller.sign_in_action.isEnabled())
        self.assertFalse(controller.sign_out_action.isEnabled())

    def run_profile_steps(self, *phases):
        with tempfile.TemporaryDirectory() as profile:
            env = os.environ.copy()
            env.update(QGIS_CUSTOM_CONFIG_PATH=profile, QGIS_AUTH_DB_DIR_PATH=profile)
            for phase in phases:
                with self.subTest(phase=phase):
                    result = subprocess.run(  # nosec B603 - fixed interpreter and test file
                        [sys.executable, str(Path(__file__).resolve()), phase, profile],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    if phase == "sign-in":
                        stored = (Path(profile) / "qgis-auth.db").read_bytes()
                        self.assertNotIn(b"fake-access-1", stored)
                        self.assertNotIn(b"fake-refresh-1", stored)

    def test_expired_code_can_be_retried_and_no_session_is_saved_on_failure(self):
        session, network, storage = self.new_session()
        dialog = dialog_module.SignInDialog(session)
        dialog.show()
        dialog.restore()
        dialog.emailEdit.setText("tester@example.test")
        dialog.sendButton.click()
        wait_until(dialog.codeEdit.isEnabled)
        dialog.codeEdit.setText("000000")
        dialog.signInButton.click()
        wait_until(lambda: "invalid or expired" in dialog.statusLabel.text())
        self.assertIsNone(session.access)
        storage.save.assert_not_called()
        dialog.codeEdit.setText("123456")
        dialog.signInButton.click()
        wait_until(lambda: session.access is not None)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(network.requests[1][1]["type"], "email")
        self.assertEqual(
            bytes(network.requests[1][2].rawHeader(b"apikey")), b"sb_publishable_test_public"
        )
        storage.save.assert_called_once_with("fake-refresh-1")
        session.stop()

    def test_enter_verifies_the_code_during_and_after_the_resend_cooldown(self):
        for cooldown_elapsed in (False, True):
            with (
                self.subTest(cooldown_elapsed=cooldown_elapsed),
                patch.object(dialog_module, "monotonic", return_value=0) as clock,
            ):
                session, network, _ = self.new_session()
                dialog = dialog_module.SignInDialog(session)
                try:
                    dialog.show()
                    dialog.restore()
                    dialog.emailEdit.setText("tester@example.test")
                    dialog.sendButton.click()
                    wait_until(dialog.codeEdit.isEnabled)
                    self.assertFalse(dialog.sendButton.isEnabled())
                    if cooldown_elapsed:
                        clock.return_value = 60
                        dialog._cooldown.setInterval(1)
                        wait_until(dialog.sendButton.isEnabled)

                    dialog.codeEdit.setText("123456")
                    QTest.keyClick(dialog.codeEdit, Qt.Key.Key_Return)
                    self.assertEqual(
                        [url.path() for url, _, _ in network.requests],
                        ["/auth/v1/otp", "/auth/v1/verify"],
                    )
                    wait_until(lambda: session.access is not None)
                finally:
                    dialog.close()
                    session.stop()

    def test_interrupted_code_request_with_http_200_can_be_retried_immediately(self):
        session, network, _ = self.new_session()
        self.addCleanup(session.stop)
        dialog = dialog_module.SignInDialog(session)
        self.addCleanup(dialog.close)
        reply = Reply(200, {}, QNetworkReply.NetworkError.RemoteHostClosedError)
        with patch.object(network, "post", return_value=reply):
            dialog.show()
            dialog.restore()
            dialog.emailEdit.setText("tester@example.test")
            dialog.sendButton.click()
            wait_until(dialog.emailEdit.isEnabled)

        self.assertIn("Could not send a code", dialog.statusLabel.text())
        self.assertTrue(dialog.sendButton.isEnabled())
        self.assertFalse(dialog.codeEdit.isEnabled())

    def test_rate_limit_on_first_code_request_persists_when_switching_email(self):
        session, network, _ = self.new_session()
        self.addCleanup(session.stop)
        dialog = dialog_module.SignInDialog(session)
        self.addCleanup(dialog.close)
        responses = iter(
            (
                (429, QNetworkReply.NetworkError.UnknownContentError),
                (200, QNetworkReply.NetworkError.NoError),
                (200, QNetworkReply.NetworkError.NoError),
            )
        )

        def post_reply(request, body):
            status, network_error = next(responses)
            return Reply(status, {}, network_error)

        with (
            patch.object(dialog_module, "monotonic", return_value=0) as clock,
            patch.object(network, "post", side_effect=post_reply) as post,
        ):
            dialog.show()
            dialog.restore()
            dialog.emailEdit.setText("tester@example.test")
            dialog.sendButton.click()
            wait_until(dialog.emailEdit.isEnabled)
            self.assertIn("Too many code requests", dialog.statusLabel.text())
            self.assertFalse(dialog.sendButton.isEnabled())
            self.assertFalse(dialog.codeEdit.isEnabled())
            dialog.sendButton.click()
            self.assertEqual(post.call_count, 1)

            clock.return_value = 1
            dialog.emailEdit.setText("other@example.test")
            self.assertTrue(dialog.sendButton.isEnabled())
            dialog.sendButton.click()
            wait_until(dialog.codeEdit.isEnabled)
            dialog.emailEdit.setText("tester@example.test")
            self.assertFalse(dialog.sendButton.isEnabled())
            self.assertFalse(dialog.codeEdit.isEnabled())

            clock.return_value = 60
            dialog._cooldown.setInterval(1)
            wait_until(dialog.sendButton.isEnabled)
            dialog.sendButton.click()
            wait_until(dialog.codeEdit.isEnabled)
            self.assertEqual(post.call_count, 3)

    def test_session_rotates_in_place_and_old_client_is_closed_on_sign_out(self):
        session, network, storage = self.new_session()
        done = Mock()
        session.verify_code("tester@example.test", "123456", done)
        wait_until(lambda: done.called)
        first = session.access
        old_client = http.HttpClient(BASE_URL, first)
        first.rejected("fake-access-1")
        wait_until(lambda: storage.save.call_count == 2)
        self.assertIs(first, session.access)
        request, _ = old_client._prepare("/functions/v1/orders")
        self.assertEqual(bytes(request.rawHeader(b"Authorization")), b"Bearer fake-access-2")
        session.sign_out()
        self.assertIsNone(session.access)
        self.assertFalse(old_client.signed_in)
        storage.clear.assert_called_once()
        self.assertEqual(network.requests[-1][0].query(), "scope=local")
        session.stop()

    def test_cancelled_get_leaves_other_requests_waiting_for_shared_refresh(self) -> None:
        refresh_started = Event()
        refresh = Mock(side_effect=refresh_started.set)
        access = auth_access.SessionAccess(refresh)
        client = http.HttpClient(BASE_URL, access)
        feedback = QgsFeedback()

        with (
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            blocking.NoError = QgsBlockingNetworkRequest.NoError
            blocking.NetworkError = QgsBlockingNetworkRequest.NetworkError
            blocking.return_value.get.return_value = blocking.NoError
            blocking.return_value.reply.return_value = BlockingReply({})
            try:
                cancelled = workers.submit(client.get, "/functions/v1/orders", feedback)
                self.assertTrue(refresh_started.wait(timeout=2))
                remaining = workers.submit(client.get, "/functions/v1/orders")
                feedback.cancel()

                response = cancelled.result(timeout=2)
                self.assertFalse(response.is_success())
                self.assertEqual(response.error_message, "Request cancelled.")
                blocking.assert_not_called()
                self.assertFalse(remaining.done())

                access.update("fake-access-2", monotonic() + 120)
                self.assertTrue(remaining.result(timeout=2).is_success())
                refresh.assert_called_once_with()
                blocking.return_value.get.assert_called_once()
                request = blocking.return_value.get.call_args.args[0]
                self.assertEqual(
                    bytes(request.rawHeader(b"Authorization")), b"Bearer fake-access-2"
                )
            finally:
                access.close()

    def test_already_cancelled_get_does_not_start_refresh_or_network_request(self) -> None:
        refresh = Mock()
        access = auth_access.SessionAccess(refresh)
        self.addCleanup(access.close)
        client = http.HttpClient(BASE_URL, access)
        feedback = QgsFeedback()
        feedback.cancel()

        with (
            patch.object(access, "credentials", return_value=(None, 0)) as credentials,
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
        ):
            response = client.get("/functions/v1/orders", feedback)

        self.assertEqual(response.error_message, "Request cancelled.")
        credentials.assert_not_called()
        refresh.assert_not_called()
        blocking.assert_not_called()

    def test_checkout_cancelled_during_refresh_does_not_send_post(self) -> None:
        refresh_started = Event()
        access = auth_access.SessionAccess(refresh_started.set)
        checkout = services.create_core_services(BASE_URL, access).checkout_service
        task_module = importlib.import_module("atlaspress_test.core.checkout.tasks")
        task = task_module.CreateCheckoutTask(checkout, QUOTE_ID, Mock())

        with (
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            try:
                result = worker.submit(task.run)
                self.assertTrue(refresh_started.wait(timeout=2))
                task.cancel()
                self.assertFalse(result.result(timeout=2))
                blocking.assert_not_called()
            finally:
                access.close()

    def test_stopping_checkout_status_monitor_cancels_dispatched_get(self) -> None:
        access = auth_access.SessionAccess(Mock())
        access.update("fake-access", monotonic() + 120)
        self.addCleanup(access.close)
        checkout = services.create_core_services(BASE_URL, access).checkout_service
        monitor = checkout_monitor_module.CheckoutStatusMonitor(checkout)
        self.addCleanup(monitor.stop)
        notified = Mock()
        monitor.status_received.connect(notified)
        monitor.recoverable_error.connect(notified)
        monitor.fatal_error.connect(notified)
        started = Event()
        cancelled = Event()

        def get(
            _request: object, _force_refresh: bool = False, feedback: QgsFeedback | None = None
        ) -> QgsBlockingNetworkRequest.ErrorCode:
            if feedback is not None:
                feedback.canceled.connect(cancelled.set, Qt.ConnectionType.DirectConnection)
            started.set()
            cancelled.wait(timeout=3)
            return QgsBlockingNetworkRequest.NetworkError

        with (
            patch.object(checkout_monitor_module, "QgsApplication") as application,
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            blocking.return_value.get.side_effect = get
            blocking.return_value.reply.return_value = None
            monitor.start(QUOTE_ID)
            task = application.taskManager.return_value.addTask.call_args.args[0]
            result = worker.submit(task.run)
            try:
                self.assertTrue(started.wait(timeout=2))
                monitor.stop()
                self.assertTrue(cancelled.wait(timeout=1))
                self.assertFalse(result.result(timeout=2))
                task.finished(False)
            finally:
                cancelled.set()

        self.assertFalse(monitor.is_active)
        notified.assert_not_called()

    def test_closing_shipping_dialog_cancels_dispatched_countries_get(self) -> None:
        access = auth_access.SessionAccess(Mock())
        access.update("fake-access", monotonic() + 120)
        self.addCleanup(access.close)
        shipping = services.create_core_services(BASE_URL, access).shipping_service
        started = Event()
        cancelled = Event()

        def get(
            _request: object, _force_refresh: bool = False, feedback: QgsFeedback | None = None
        ) -> QgsBlockingNetworkRequest.ErrorCode:
            if feedback is not None:
                feedback.canceled.connect(cancelled.set, Qt.ConnectionType.DirectConnection)
            started.set()
            cancelled.wait(timeout=3)
            return QgsBlockingNetworkRequest.NetworkError

        with (
            patch.object(shipping_dialog_module, "QgsApplication") as application,
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            blocking.return_value.get.side_effect = get
            blocking.return_value.reply.return_value = None
            dialog = shipping_dialog_module.ShippingAddressDialog(shipping, Mock(), Mock())
            self.addCleanup(dialog.reject)
            dialog.show()
            task = application.taskManager.return_value.addTask.call_args.args[0]
            result = worker.submit(task.run)
            try:
                self.assertTrue(started.wait(timeout=2))
                dialog.reject()
                self.assertTrue(cancelled.wait(timeout=1))
                self.assertFalse(result.result(timeout=2))
                task.finished(False)
            finally:
                cancelled.set()

        self.assertFalse(dialog.isVisible())
        self.assertIs(dialog.dialogStackedWidget.currentWidget(), dialog.dialogLoadingPage)

    def test_cancelling_mockup_poll_cancels_dispatched_get(self) -> None:
        access = auth_access.SessionAccess(Mock())
        access.update("fake-access", monotonic() + 120)
        self.addCleanup(access.close)
        service = services.create_core_services(BASE_URL, access).mockup_service
        completed = Mock()
        task = mockup_monitor_module.GetMockupTask(service, "mockup-id", completed)
        started = Event()
        cancelled = Event()

        def get(
            _request: object, _force_refresh: bool = False, feedback: QgsFeedback | None = None
        ) -> QgsBlockingNetworkRequest.ErrorCode:
            if feedback is not None:
                feedback.canceled.connect(cancelled.set, Qt.ConnectionType.DirectConnection)
            started.set()
            cancelled.wait(timeout=3)
            return QgsBlockingNetworkRequest.NetworkError

        with (
            patch.object(http, "QgsBlockingNetworkRequest") as blocking,
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            blocking.return_value.get.side_effect = get
            blocking.return_value.reply.return_value = None
            result = worker.submit(task.run)
            try:
                self.assertTrue(started.wait(timeout=2))
                task.cancel()
                self.assertTrue(cancelled.wait(timeout=1))
                self.assertFalse(result.result(timeout=2))
                task.finished(False)
            finally:
                cancelled.set()

        completed.assert_called_once_with(None, None)

    def test_cancelling_dispatched_patch_aborts_the_reply(self) -> None:
        class PendingReply(QObject):
            finished = pyqtSignal()

            def __init__(self) -> None:
                super().__init__()
                self._finished = False
                self.aborted = False

            def isFinished(self) -> bool:
                return self._finished

            def finish(self) -> None:
                self._finished = True
                self.finished.emit()

            @pyqtSlot()
            def abort(self) -> None:
                self.aborted = True
                self.finish()

        access = auth_access.SessionAccess(Mock())
        access.update("fake-access", monotonic() + 120)
        self.addCleanup(access.close)
        client = http.HttpClient(BASE_URL, access)
        feedback = QgsFeedback()
        reply = PendingReply()
        timeout = QTimer(singleShot=True)
        timeout.timeout.connect(reply.finish)
        timeout.start(1000)
        try:
            with patch.object(http, "QgsNetworkAccessManager") as manager:
                manager.instance.return_value.sendCustomRequest.return_value = reply
                QTimer.singleShot(0, feedback.cancel)
                response = client.patch("/functions/v1/quotes/quote-id", feedback=feedback)
                manager.instance.return_value.sendCustomRequest.assert_called_once()
            self.assertEqual(response.error_message, "Request cancelled.")
            self.assertTrue(reply.aborted)
        finally:
            timeout.stop()

    def test_get_stops_refreshing_after_second_http_401(self) -> None:
        def refresh() -> None:
            access.update("fake-access-2", monotonic() + 120)

        refresh_request = Mock(side_effect=refresh)
        access = auth_access.SessionAccess(refresh_request)
        self.addCleanup(access.close)
        access.update("fake-access-1", monotonic() + 120)
        client = http.HttpClient(BASE_URL, access)
        with patch.object(http, "QgsBlockingNetworkRequest") as blocking:
            blocking.return_value.get.return_value = QgsBlockingNetworkRequest.NetworkError
            blocking.return_value.reply.return_value = BlockingReply({}, 401)
            response = client.get("/functions/v1/orders")

        self.assertEqual(response.status_code(), 401)
        self.assertEqual(blocking.return_value.get.call_count, 2)
        refresh_request.assert_called_once_with()
        self.assertTrue(client.signed_in)

    def test_restore_can_defer_unlock_and_does_not_clear_on_outage(self):
        session, _, storage = self.new_session()
        storage.has_session.return_value = True
        storage.unlock.side_effect = [False, True]
        storage.load.return_value = "saved-token"
        session.repository.refresh = Mock(
            side_effect=lambda token, callback: (self.deliver(callback, 503, {}))
        )
        done = Mock()
        session.restore(done)
        done.assert_called_once_with("locked")
        storage.unlock.assert_called_once_with(prompt=False)
        session.repository.refresh.assert_not_called()

        done.reset_mock()
        session.restore(done, prompt=True)
        wait_until(lambda: done.called)
        done.assert_called_once_with("unavailable")
        self.assertEqual(storage.unlock.call_args_list, [call(prompt=False), call(prompt=True)])
        storage.clear.assert_not_called()
        session.stop()

    def test_malformed_refresh_error_preserves_saved_session(self):
        session, _, storage = self.new_session()
        self.addCleanup(session.stop)
        storage.has_session.return_value = True
        storage.load.return_value = "saved-token"
        restored = Mock()

        with patch.object(session.repository, "refresh") as refresh:
            session.restore(restored)
            complete = refresh.call_args.args[-1]
            complete(503, {"error_code": ["temporarily_unavailable"]})

        restored.assert_called_once_with("unavailable")
        storage.clear.assert_not_called()

    def test_long_token_lifetime_completes_sign_in(self):
        session, _, storage = self.new_session()
        self.addCleanup(session.stop)
        verified = Mock()
        access_changed = Mock()
        session.access_changed.connect(access_changed)

        with patch.object(session.repository, "verify_code") as verify:
            session.verify_code("tester@example.test", "123456", verified)
            complete = verify.call_args.args[-1]
            complete(200, dict(session_data(1), expires_in=30 * 24 * 60 * 60))

        access_changed.assert_called_once_with(session.access)
        verified.assert_called_once_with("ready", "")
        storage.save.assert_called_once_with("fake-refresh-1")
        self.assertEqual(session.access.credentials(), ("fake-access-1", 0))
        self.assertTrue(session._refresh_timer.isActive())

    def test_late_logout_completion_does_not_prevent_cancelling_new_logout(self):
        session, _, _ = self.new_session()
        self.addCleanup(session.stop)
        first_reply = Mock()
        next_reply = Mock()
        with (
            patch.object(session.repository, "verify_code") as verify,
            patch.object(
                session.repository, "sign_out", side_effect=[first_reply, next_reply]
            ) as sign_out,
        ):
            session.verify_code("tester@example.test", "123456", Mock())
            verify.call_args.args[-1](200, session_data(1))
            session.sign_out()
            first_complete = sign_out.call_args.args[-1]

            session.verify_code("tester@example.test", "123456", Mock())
            verify.call_args.args[-1](200, session_data(2))
            session.sign_out()
            first_reply.abort.assert_called_once_with()
            first_complete(0, {})

            session.stop()
            next_reply.abort.assert_called_once_with()

    @staticmethod
    def deliver(callback, status, data):
        reply = Reply(status, data)
        reply.finished.connect(lambda: callback(status, data))
        return reply

    def test_invalid_saved_session_is_cleared(self):
        session, _, storage = self.new_session()
        storage.has_session.return_value = True
        storage.load.return_value = "saved-token"
        session.repository.refresh = Mock(
            side_effect=lambda token, callback: self.deliver(
                callback, 400, {"error_code": "refresh_token_not_found"}
            )
        )
        done = Mock()
        session.restore(done)
        wait_until(lambda: done.called)
        done.assert_called_once_with("invalid")
        storage.clear.assert_called_once()
        session.stop()

    def test_failed_encrypted_write_leaves_user_signed_out(self):
        session, _, storage = self.new_session()
        storage.save.return_value = False
        done = Mock()
        session.verify_code("tester@example.test", "123456", done)
        wait_until(lambda: done.called)
        done.assert_called_once_with("storage-error", "")
        self.assertIsNone(session.access)
        storage.clear.assert_called_once()
        session.stop()

    def test_stopping_during_unlock_prevents_session_restore(self):
        session, _, storage = self.new_session()
        storage.has_session.return_value = True
        storage.load.return_value = "saved-token"
        session.repository.refresh = Mock()
        done = Mock()

        def unlock_then_stop(prompt):
            session.stop()
            return True

        storage.unlock.side_effect = unlock_then_stop
        session.restore(done, prompt=True)

        session.repository.refresh.assert_not_called()
        done.assert_not_called()

    def test_closing_sign_in_during_unlock_does_not_request_a_code(self):
        session, network, storage = self.new_session()
        self.addCleanup(session.stop)
        dialog = dialog_module.SignInDialog(session)
        dialog.show()
        dialog.restore()
        dialog.emailEdit.setText("tester@example.test")

        def unlock_then_close(prompt):
            dialog.reject()
            return True

        storage.unlock.side_effect = unlock_then_close
        dialog.sendButton.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(network.requests, [])

    def test_cancelling_verification_aborts_request_and_ignores_late_success(self):
        session, _, storage = self.new_session()
        self.addCleanup(session.stop)
        reply = Mock()
        done = Mock()
        with patch.object(session.repository, "verify_code", return_value=reply) as verify:
            session.verify_code("tester@example.test", "123456", done)
            session.cancel()
            reply.abort.assert_called_once_with()
            finished = verify.call_args.args[-1]
            finished(200, session_data(1))
        self.assertIsNone(session.access)
        done.assert_not_called()
        storage.save.assert_not_called()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in {
        "sign-in",
        "restart",
        "signed-out",
        "sign-out-locked",
        "sign-out-offline",
    }:
        run_profile_step(sys.argv[1], sys.argv[2])
    else:
        unittest.main()
