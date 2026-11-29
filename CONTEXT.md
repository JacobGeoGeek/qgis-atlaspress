# AtlasPress QGIS Plugin Context

AtlasPress lets a QGIS user export a map layout, choose a print product and shipping,
pay through Stripe Checkout, and view saved orders and tracking information.

This repository owns the desktop UI, export/image preparation, background client tasks,
and parsing/display of backend responses. The
[backend](https://github.com/JacobGeoGeek/atlaspress) owns saved orders, payment verification,
provider communication, fulfillment, tracking synchronization, and notification emails.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Layout | The QGIS print layout chosen by the user. |
| Export | A snapshot of the layout prepared as an opaque sRGB JPEG for the print workflow. |
| Asset | The backend's privately stored production map export. |
| Product | A print option such as a poster size returned by the backend catalog. |
| Mockup | An optional product preview, not the production print file. |
| Quote | A backend-saved selection of product, quantity, recipient, shipping, and price. |
| Checkout | Stripe's browser payment flow, whose saved status the plugin polls through the backend. |
| Order | The backend's saved order after verified payment. The plugin cannot declare it paid. |
| Shipment | One package; one order can contain several packages or replacement packages. |
| Tracking | The backend's saved shipment information shown in My Orders. |
| Refresh | A new read of saved backend data, not a request to synchronize Printful. |
| Task | Background client work using QgsTask; UI updates happen on the main thread. |
| Generation | A request/version marker used to reject callbacks that no longer match the current UI state. |

## Important Distinctions

- Use public order IDs in the order-detail interface, not database-internal order IDs.
- The success browser page does not prove payment; the backend's authenticated status does.
- A preview failure need not prevent continuing after a valid asset/product selection.
- `SHIPPED` may mean partial shipping and never implies delivery.
- The plugin reads tracking; it does not call provider APIs or internal reconciliation endpoints.
- Current local access-token configuration is development setup, not a production login implementation.

Read [the development guide](docs/development.md) for setup and verification and
[AGENTS.md](AGENTS.md) for coding rules.
