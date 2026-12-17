from typing import NamedTuple

from qgis.PyQt.QtCore import QAbstractListModel, QModelIndex, QObject, Qt, pyqtSignal

from ...core.checkout.models import UnpaidQuote
from ...core.order.models import OrderSummary
from .unpaid_quote_details import quote_expiry, quote_status, quote_total


class OrderCard(NamedTuple):
    status: str
    product: str
    total: str


class OrderListModel(QAbstractListModel):
    OrderRole = Qt.ItemDataRole.UserRole + 1
    UnpaidQuoteRole = Qt.ItemDataRole.UserRole + 2
    CardRole = Qt.ItemDataRole.UserRole + 3
    fetch_requested = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._orders: list[OrderSummary] = []
        self._unpaid_quotes: list[UnpaidQuote] = []
        self._has_more = False
        self._loading = False
        self._failed = False
        self._active = False

    @property
    def orders(self) -> list[OrderSummary]:
        return list(self._orders)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._unpaid_quotes) + len(self._orders)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < self.rowCount():
            return None

        row = index.row()
        if row < len(self._unpaid_quotes):
            quote = self._unpaid_quotes[row]
            if role == self.UnpaidQuoteRole:
                return quote
            if role == Qt.ItemDataRole.ToolTipRole:
                return quote_expiry(quote) or None
            if role not in (
                self.CardRole,
                Qt.ItemDataRole.DisplayRole,
                Qt.ItemDataRole.AccessibleTextRole,
            ):
                return None
            product = quote.product_name or "Product details unavailable"
            card = OrderCard(
                quote_status(quote), f"{product} · Qty {quote.quantity}", quote_total(quote)
            )
        else:
            order = self._orders[row - len(self._unpaid_quotes)]
            if role == self.OrderRole:
                return order
            if role == Qt.ItemDataRole.UserRole:
                return order.public_order_id
            if role == Qt.ItemDataRole.ToolTipRole:
                date = order.created_at.astimezone().strftime("%b %d, %Y %H:%M %Z")
                return f"Order {order.public_order_id}\nPlaced {date}"
            if role not in (
                self.CardRole,
                Qt.ItemDataRole.DisplayRole,
                Qt.ItemDataRole.AccessibleTextRole,
            ):
                return None
            product = order.product.name if order.product else "Product details unavailable"
            card = OrderCard(
                order.status.value,
                f"{product} · Qty {order.quantity}",
                f"{order.currency} {order.total:.2f}",
            )

        if role == self.CardRole:
            return card
        return "\n".join(card)

    def canFetchMore(self, parent: QModelIndex = QModelIndex()) -> bool:
        return (
            not parent.isValid()
            and self._active
            and self._has_more
            and not self._loading
            and not self._failed
        )

    def fetchMore(self, parent: QModelIndex = QModelIndex()) -> None:
        if self.canFetchMore(parent):
            self._loading = True
            self.fetch_requested.emit()

    def clear(self) -> None:
        self.beginResetModel()
        self._orders.clear()
        self._unpaid_quotes.clear()
        self._has_more = False
        self._loading = False
        self._failed = False
        self._active = False
        self.endResetModel()

    def set_unpaid_quotes(self, quotes: list[UnpaidQuote]) -> None:
        if self._unpaid_quotes == quotes:
            return
        if self._unpaid_quotes:
            self.beginRemoveRows(QModelIndex(), 0, len(self._unpaid_quotes) - 1)
            self._unpaid_quotes.clear()
            self.endRemoveRows()
        if quotes:
            self.beginInsertRows(QModelIndex(), 0, len(quotes) - 1)
            self._unpaid_quotes.extend(quotes)
            self.endInsertRows()

    def append_orders(self, orders: list[OrderSummary]) -> None:
        if orders:
            start = self.rowCount()
            self.beginInsertRows(QModelIndex(), start, start + len(orders) - 1)
            self._orders.extend(orders)
            self.endInsertRows()

    def begin_fetch(self) -> None:
        self._loading = True
        self._failed = False

    def update_orders(self, orders: list[OrderSummary], replace: bool = False) -> None:
        """Update by public ID without resetting selection or pagination state."""
        offset = len(self._unpaid_quotes)
        if replace:
            wanted = {order.public_order_id for order in orders}
            for row in range(len(self._orders) - 1, -1, -1):
                if self._orders[row].public_order_id not in wanted:
                    self.beginRemoveRows(QModelIndex(), row + offset, row + offset)
                    self._orders.pop(row)
                    self.endRemoveRows()
            for row, order in enumerate(orders):
                source = next(
                    (
                        i
                        for i, item in enumerate(self._orders)
                        if item.public_order_id == order.public_order_id
                    ),
                    None,
                )
                if source is None:
                    self.beginInsertRows(QModelIndex(), row + offset, row + offset)
                    self._orders.insert(row, order)
                    self.endInsertRows()
                elif source != row:
                    self.beginMoveRows(
                        QModelIndex(), source + offset, source + offset, QModelIndex(), row + offset
                    )
                    self._orders.insert(row, self._orders.pop(source))
                    self.endMoveRows()
        updates = {order.public_order_id: order for order in orders}
        for row, previous in enumerate(self._orders):
            updated = updates.get(previous.public_order_id, previous)
            if updated != previous:
                self._orders[row] = updated
                index = self.index(row + offset, 0)
                self.dataChanged.emit(index, index)

    def finish_fetch(self, has_more: bool, failed: bool = False) -> None:
        self._has_more = has_more
        self._loading = False
        self._failed = failed
        self.layoutChanged.emit()

    def set_active(self, active: bool) -> None:
        self._active = active
