# AtlasPress QGIS Plugin Context

AtlasPress lets a QGIS user export a map layout, choose a print product and shipping,
pay through Stripe Checkout, and view saved orders and tracking information.

This repository owns the desktop UI, export/image preparation, background client tasks,
and parsing/display of backend responses. The
[backend](https://github.com/JacobGeoGeek/atlaspress) owns account enrollment, API authorization,
saved orders, payment verification, provider communication, fulfillment, tracking synchronization,
and notification emails.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Beta enrollment | The AtlasPress owner's approval and activation of a tester's account for sign-in. |
| AtlasPress account | The approved identity that owns a user's AtlasPress assets, quotes, mockups, and orders. |
| Email code | A one-time code sent to an approved email address to sign in to AtlasPress from QGIS. |
| AtlasPress session | A signed-in QGIS user's access to AtlasPress as a specific AtlasPress account. |
| Layout | The QGIS print layout chosen by the user. |
| Export | A snapshot of the layout prepared as an opaque sRGB JPEG for the print workflow. |
| Asset | The backend's privately stored production map export. |
| Product | A print option such as a poster size returned by the backend catalog. |
| Mockup | An optional product preview, not the production print file. |
| Quote | A backend-saved selection of product, quantity, recipient, shipping, and price. |
| Checkout | Stripe's browser payment flow, whose saved status the plugin polls through the backend. |
| Stripe Checkout Session | A payment session for a quote that remains usable on Stripe's hosted page while Stripe keeps it open. |
| Order | The backend's saved order after verified payment. The plugin cannot declare it paid. |
| Shipment | One package; one order can contain several packages or replacement packages. |
| Tracking | The backend's saved shipment information shown in My Orders. |
| Refresh | A new read of saved backend data, not a request to synchronize Printful. |
| Task | Background client work using QgsTask; UI updates happen on the main thread. |
| Generation | A request/version marker used to reject callbacks that no longer match the current UI state. |

## Important Distinctions

- Use public order IDs in the order-detail interface, not database-internal order IDs.
- Beta enrollment grants access to sign in. Ordering eligibility is tracked separately.
- The success browser page does not prove payment; the backend's authenticated status does.
- An AtlasPress session grants access to Checkout and My Orders in QGIS. A Stripe Checkout Session governs whether the hosted payment page can accept payment.
- A preview failure need not prevent continuing after a valid asset/product selection.
- `SHIPPED` may mean partial shipping and never implies delivery.
- The plugin reads tracking; it does not call provider APIs or internal reconciliation endpoints.

Read [the development guide](docs/development.md) for setup and verification and
[AGENTS.md](AGENTS.md) for coding rules.
