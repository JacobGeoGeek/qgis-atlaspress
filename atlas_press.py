from qgis.core import Qgis, QgsMessageLog
from qgis.gui import QgisInterface, QgsLayoutDesignerInterface
from typing_extensions import Final

from . import resources  # noqa: F401  Needed to register Qt resources
from .controllers import LayoutDesignerController
from .controllers.authentication_controller import AuthenticationController
from .controllers.order_history_controller import OrderHistoryController
from .core.auth.access import SessionAccess
from .core.config.config import load_backend_config
from .core.services import CoreServices, create_atlaspress_session, create_core_services


class AtlasPress:
    def __init__(self, iface: QgisInterface) -> None:
        self._iface: Final[QgisInterface] = iface
        self._services: CoreServices | None = None
        self._order_history_controller = OrderHistoryController(iface)

        try:
            self._config = load_backend_config()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self._config = None

        session = None

        if self._config is not None:
            session = create_atlaspress_session(self._config, iface.mainWindow())

        self._authentication_controller = AuthenticationController(
            iface, session, self._set_session
        )

        self._layout_designer_controllers_by_designer: Final[
            dict[QgsLayoutDesignerInterface, LayoutDesignerController]
        ] = {}

    def initGui(self):
        self._order_history_controller.install()

        auth = self._authentication_controller

        self._iface.addPluginToWebMenu("Atlas Press", auth.sign_in_action)
        self._iface.addPluginToWebMenu("Atlas Press", auth.sign_out_action)

        auth.start()

        QgsMessageLog.logMessage(
            "Initializing AtlasPress plugin.",
            "AtlasPress",
            level=Qgis.Info,
        )

        self._iface.layoutDesignerOpened.connect(self._on_layout_designer_opened)
        self._iface.layoutDesignerWillBeClosed.connect(self._on_layout_designer_closed)

    def unload(self):
        auth = self._authentication_controller
        auth.stop()

        self._services = None

        for action in (auth.sign_in_action, auth.sign_out_action):
            self._iface.removePluginWebMenu("Atlas Press", action)
            action.deleteLater()

        self._order_history_controller.unload()

        QgsMessageLog.logMessage(
            "Unloading AtlasPress plugin.",
            "AtlasPress",
            level=Qgis.Info,
        )

        self._iface.layoutDesignerOpened.disconnect(self._on_layout_designer_opened)
        self._iface.layoutDesignerWillBeClosed.disconnect(self._on_layout_designer_closed)

        for controller in self._layout_designer_controllers_by_designer.values():
            controller.remove_export_to_atlas_actions()

        self._layout_designer_controllers_by_designer.clear()

    def _set_session(self, access: SessionAccess | None) -> bool:
        checkout_was_open = access is None and any(
            controller.checkout_opened
            for controller in self._layout_designer_controllers_by_designer.values()
        )

        config = self._config
        self._services = (
            create_core_services(config.base_url, access)
            if config is not None and access is not None
            else None
        )

        self._order_history_controller.set_session(
            self._services.order_service if self._services is not None else None,
            self._services.checkout_service if self._services is not None else None,
        )

        for controller in self._layout_designer_controllers_by_designer.values():
            controller.set_session(self._services)

        return checkout_was_open

    def _on_layout_designer_opened(self, designer: QgsLayoutDesignerInterface):
        QgsMessageLog.logMessage(
            f"Layout designer opened, adding AtlasPress actions. {id(designer)}",
            "AtlasPress",
            level=Qgis.Info,
        )
        controller: Final[LayoutDesignerController] = LayoutDesignerController(
            designer,
            self._services,
        )

        controller.add_export_to_atlas_actions()
        self._layout_designer_controllers_by_designer[designer] = controller

    def _on_layout_designer_closed(self, designer: QgsLayoutDesignerInterface):
        controller: Final[LayoutDesignerController | None] = (
            self._layout_designer_controllers_by_designer.get(designer)
        )

        if controller is not None:
            controller.remove_export_to_atlas_actions()
            QgsMessageLog.logMessage(
                f"Layout designer closed, removing AtlasPress actions. {id(designer)}",
                "AtlasPress",
                level=Qgis.Info,
            )

            del self._layout_designer_controllers_by_designer[designer]
