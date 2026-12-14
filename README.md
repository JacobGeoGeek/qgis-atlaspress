# qgis-atlaspress

QGIS plugin for AtlasPress layout export and publishing workflows.

## Start Here

- [Development guide](docs/development.md): QGIS Python setup, safe tests, generated UI, and packaging.
- [Agent guide](AGENTS.md): code structure, conventions, safety rules, and optional skill workflow.
- [Project context](CONTEXT.md): product terms and what the plugin and backend each own.

Automated tests use fake requests, not real payment or fulfillment services:

```sh
make test QGIS_PYTHON=/path/to/qgis-enabled-python
```

## UI Design

Open Qt Designer with:

```bash
make designer
```

The `Makefile` uses `DESIGNER=/opt/homebrew/bin/designer` by default. Developers with a different installation path can override it per command:

```bash
make designer DESIGNER=/path/to/designer
```

## Resources

This plugin uses a Qt resource file at [resources.qrc](resources.qrc). When icons are edited, added, or renamed, regenerate [resources.py](resources.py) with:

```bash
make -B resources
```

The `Makefile` expects `rcc` to be available on your shell `PATH`. If your binary lives elsewhere, override it for a single run:

```bash
make resources RCC=/path/to/rcc
```

## Packaging

Build a ZIP for the beta with the project's public configuration.

```bash
make package BACKEND_CONFIG=/path/to/beta-public-config.json
```

The ZIP is created in `dist/` and excludes local configuration and session
credentials. See the [development guide](docs/development.md) for local packaging
and setup.

## Sign In

Choose **Web > Atlas Press > Sign In** and enter the one-time code sent to your
approved beta email address. Once you are signed in, you can export a layout or
open My Orders. **Sign Out** clears the saved session for this QGIS profile.

## Product Previews

Opening product selection exports a snapshot of the layout and uploads it once.
Choose a product and size to generate its preview. Changing sizes reuses that
upload; restart the order flow to include subsequent map edits.

Preview generation is optional: once the map is uploaded and a size is selected,
Continue to Shipping works even if the preview is still generating or failed.
Retry is available for recoverable preview failures. Back from shipping preserves
the uploaded asset and selection.

## My Orders

Open **Web > Atlas Press > My Orders** to browse saved orders and their details.
More orders load automatically as you scroll; Refresh Orders starts a new list.
Use Status to filter all your orders and Sort by to choose newest or oldest
first. Changes apply immediately; Reset restores All orders and Newest first.
Your selections stay active while browsing details or refreshing the list.
The latest orders load when My Orders opens. Use Refresh Orders to update the
list while it stays open; refreshing restarts pagination with your current filters.
Opening an order fetches its latest saved details; use Refresh Details for further
updates. Shipping & Tracking lists available packages and lets you open their
tracking pages in your browser.
Previews are optional and do not change or confirm orders.

Closing My Orders clears its displayed data and cancels requests. Product
previews are temporary and are not stored as a persistent local cache.

## Development

See the [development guide](docs/development.md) for local setup and verification.
