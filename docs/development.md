# Local Development

## Tools and Supported Versions

The plugin metadata declares QGIS 4.0 through 4.99. That is the declared support range,
not evidence that every release has been tested. Use Python 3.12-compatible code and
QGIS's own Qt bindings (`qgis.PyQt`). The agent-readiness tests were verified with
QGIS 4.4.0, Python 3.12.11, and Qt 6.11.3 on macOS.

A normal Python virtual environment does not include QGIS. Install QGIS through its
normal distribution, then identify a Python executable that can import both `qgis.core`
and `qgis.PyQt`. Do not try to fix missing QGIS bindings with an unrelated PyPI package.
For example, on the verified macOS installation:

```sh
/Applications/QGIS-final-4_4_0.app/Contents/MacOS/python -c \
  'import sys; from qgis.core import Qgis; print(sys.version); print(Qgis.QGIS_VERSION)'
```

Use your own installation path; do not commit machine-specific paths into the Makefile.
On another operating system use the environment supplied by that QGIS distribution.
If Qt or QGIS cannot load its libraries/plugins, fix that runtime setup before testing;
the offscreen setting avoids opening windows but does not install the required libraries.

Development formatters and scanners live in a separate virtual environment:

```sh
python3.12 -m venv .venv
make install-dev
```

Install requires internet access to retrieve the versions in `requirements-dev.txt`.
It does not install QGIS. The `VENV` Makefile variable can select another tools environment.

## Configuration

For a local install, copy `config.example.json` to `config.json` in the installed
plugin folder. Set `supabase.baseUrl` and `supabase.publishableKey` to your test
project's URL and public publishable key. Reload the plugin after changing them.
If `config.json` is absent, the plugin reads the optional release `backend.json`.
The configuration accepts HTTPS and allows HTTP for a loopback development server.
For internationalized hostnames, use the ASCII (Punycode) form in `baseUrl`.

Provision a dedicated invited account in the test backend. In QGIS, choose
**Web > Atlas Press > Sign In**, enter its email address, and request a code.
For local Supabase, read the code in its local email viewer at
`http://127.0.0.1:54324`. The plugin uses the encrypted QGIS Authentication Database
to save the refresh token. QGIS can prompt for its master password when Sign In
needs to unlock the database. My Orders and Export to AtlasPress are available
after the plugin establishes the session.

A normal close or plugin reload keeps the saved session. Sign Out ends the current
session and clears account data. Old development access tokens in `config.json`
have no effect. Only use the public project key in plugin configuration.
If your saved session predates profile-specific storage, sign in again once.
Older entries lack a profile identifier and are left in the Authentication Database.

## Preview Backend

The backend must support create, status, and retry under
`/functions/v1/mockups`. Local Printful testing requires a publicly accessible
source-image URL. Follow the
[backend local-development guide](https://github.com/JacobGeoGeek/atlaspress/blob/main/docs/local-development.md)
for the optional artwork tunnel. The launcher can still call real Printful APIs.
Only run this manual workflow with an agreed local/test backend and Stripe test payments.
The automated tests below do not require a backend, configuration file, token, or tunnel.

## Automated Tests

Run from this repository's root with QGIS's Python environment:

```bash
make test QGIS_PYTHON=/Applications/QGIS-final-4_4_0.app/Contents/MacOS/python
```

`QGIS_PYTHON` defaults to `python3`; override it if that executable cannot import QGIS.
The test target checks the imports and runs unittest with `QT_QPA_PLATFORM=offscreen`.
Tests use mocked HTTP clients and fake fixtures, not live backend/provider requests.
Name files `test_<feature>.py` and methods `test_<observable_behavior>`. Reuse existing
fixtures, mocks, and Qt event helpers; test error and cancellation behavior as well as success.

For one file, use the same QGIS Python executable directly:

```sh
QT_QPA_PLATFORM=offscreen /Applications/QGIS-final-4_4_0.app/Contents/MacOS/python \
  -m unittest discover -s tests -p 'test_order_tracking.py' -v
```

Read-only checks are separate from code generation and formatting:

```sh
make format-check
make lint
make scan
make check QGIS_PYTHON=/path/to/qgis-enabled-python
```

Run `make check` serially (without `-j`). It runs format-check, lint, security scans,
and tests, stopping at the first failed prerequisite. Run individual targets to investigate
the remaining checks. Secret scanning uses `--no-verify` so candidates are not sent to
providers for validation. The secret scanner reports candidates but does not fail merely
because it found one: review its JSON results even when the command exits successfully.
`make format` intentionally rewrites files; use it only for an agreed formatting change.
Black/isort use `pyproject.toml`; Flake8 uses `.flake8`. Keep their existing settings.
Scanner output can identify sensitive local files; review it before sharing it.

## Code Structure and Threading

The root `classFactory` creates the plugin; `atlas_press.py` registers QGIS actions and
cleans them up during unload. Controllers connect UI actions to feature services.
Repositories send requests through the shared HTTP client, and models parse responses.
`core/services.py` assembles the shared dependencies.

Use background `QgsTask.run()` methods for appropriate data/network work, not widget
updates or access to main-thread QGIS objects. Completion callbacks and Qt signals
return data to the main thread. Keep generation checks that reject outdated responses
after a selection change, dialog close, user change, or unload. Cancel timers, tasks,
and network replies as part of their owning workflow's cleanup.

## UI Sources and Packaging

Edit Designer `.ui` files and generate their `*_ui.py` files with `make ui`. Edit icons
and `resources.qrc`, then run `make -B resources` to generate `resources.py`. Force this
target after icon-only changes because its normal dependency is the resource manifest.
These commands
write generated source: review and include the matching outputs when changing their inputs.
Use the QGIS-compatible Qt tools; override `PYUIC`, `RCC`, and `DESIGNER` when needed.
The UI generation step converts direct PyQt6 imports to `qgis.PyQt` imports. Resource
generation also converts PySide6/PyQt6 imports to `qgis.PyQt`, since the available Qt
resource compiler can otherwise produce bindings that differ from QGIS's own bindings.

`make package` creates `dist/AtlasPress.zip` from the runtime files. It excludes
local configuration, tests, and environment files. To produce a ZIP that connects
to the hosted beta after installation, supply its public backend configuration.

```sh
make package BACKEND_CONFIG=/path/to/beta-public-config.json
```

Use the structure from `config.example.json`. The build writes only the project URL
and public publishable key to the ZIP's `backend.json`. A ZIP built without
`BACKEND_CONFIG` requires a local `config.json` after installation. Install the
reviewed archive through QGIS's Plugin Manager or use your development profile.

## Authentication Verification

The automated restart test uses offscreen QGIS processes with an isolated,
encrypted Authentication Database and mocked HTTP. It signs in through the dialog
in the first process, then restores the session in the second and opens My Orders.
It checks Checkout creation and status under the same account, refresh rotation, and
sign-out across another restart. Run the suite above before verifying an agreed test deployment.

1. Sign in with an invited test account and open My Orders after restarting QGIS.
2. Enter an invalid or expired code and retry with a valid one. Cancel the QGIS
   database prompt on a locked profile and confirm the plugin stays signed out.
3. In a test deployment, enter Checkout with the same account. Use Stripe test
   payment only. Verify the browser can complete an open Checkout while QGIS is
   signed out, then sign in again and check My Orders.
4. Sign out and restart. Verify My Orders and Export to AtlasPress stay disabled.
   Sign in with a second test account and verify the first account's data is gone.

## My Orders Verification

Use two genuine test-user sessions to check empty history, automatic pagination,
details, absent or expired previews, and request failures.

Load orders for user A, then sign out and sign in as user B, including while
requests or preview downloads are pending. Verify that user A's
rows, details, and images are cleared and that delayed callbacks cannot restore
them. Changes to configuration are not watched while the plugin is running.

Reading existing history requires no Stripe payment or Printful confirmation.

Deploy the backend order filtering/sorting enhancement before using the updated
plugin. List requests send `sort=newest` or `sort=oldest` and optionally a stored
`status` value. Filtering and ordering apply to all matching orders on the server,
not only the loaded rows. Existing backend versions reject these new parameters;
the plugin displays that request failure rather than silently filtering locally.

Verify status/sort combinations across several pages, rapid selection changes,
Reset, and manual refresh. Back from details retains the selections;
closing and reopening My Orders restores the defaults. Check that an order whose
status leaves the selected filter disappears from the list but its open details
remain readable.

The orders list loads when My Orders opens. Refresh Orders starts a new request
from page one, preserving the selected status and sort but clearing the old rows
and cursor. Pagination loads subsequent pages; it does not refresh existing rows.
Neither the list nor order details are polled periodically. Returning from details
preserves the loaded list and scroll position without requesting a refresh.

Order details are fetched on each opening and through Refresh Details. Detail
refresh retains displayed information during the request and temporary failures.
It does not repeatedly download previews or bypass their bounded retry action.
The preview-download timeout and expired-preview URL handling remain in place;
they are independent of order refresh. Closing, plugin unload, and HTTP 401 still
cancel requests and prevent stale callbacks from restoring data.

## Shipping And Tracking Verification

Use the [backend tracking guide](https://github.com/JacobGeoGeek/atlaspress/blob/main/docs/order-tracking.md)
and local tests for fixtures containing null
tracking, multiple packages, nullable fields, and reshipments. The plugin reads
the stored `tracking.shipments` collection through the existing authenticated
order-detail endpoint. It never calls Printful or protected reconciliation routes
and does not need webhook, worker, or provider secrets.

Verify carrier, service, leading-zero tracking numbers, locally formatted shipped
dates, and reshipment markers. Track Package opens only HTTP/HTTPS links after a
click, using the system browser without backend authorization headers. Check
missing links and browser-opening failures without hiding the order details.

Refresh Details should replace changed packages without duplicating unchanged
ones, retain payment and preview information, and leave list filters unchanged.
Check that closing, Back to Orders, expired credentials, and plugin unload clear
tracking data and prevent delayed responses from restoring it. Missing tracking
does not mean an order is unshipped; SHIPPED can mean only part of an order shipped
and never implies delivery. No real Printful order confirmation is required.

## Verification Baseline

Record existing check failures separately from changes introduced by the current work.
Do not reformat generated files or loosen checks simply to get a green result.

Agent-readiness baseline (2026-11-28): all 87 tests passed with the QGIS Python runtime
listed above; Flake8 passed. The read-only formatting checks found existing issues:
isort flags `core/product/product_repository.py`; Black flags
`core/shipping/shipping_service.py` and `ui/product/product_selection_dialog.py`.
Consequently `make check` currently stops at format-check; the other targets were run
individually. Those application files were not reformatted as part of this setup.
Bandit reported no issues. The secret scan reports a fake Basic Auth credential used in
`tests/test_order_tracking.py`; this is test input, not a real credential. Review future
findings rather than using this observation as a blanket exception for test files.
