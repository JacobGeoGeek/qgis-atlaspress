# QGIS Plugin Agent Guide

## Start Here

Read [CONTEXT.md](CONTEXT.md) for the product vocabulary and responsibility split.
Use [docs/development.md](docs/development.md) for setup, tests, UI generation, and packaging.
This repository owns the desktop client. The backend is `JacobGeoGeek/atlaspress`.

## Code Map

- `__init__.py` and `atlas_press.py`: QGIS plugin loading, menu registration, and unload.
- `controllers/`: connect UI actions to the order/export workflows and manage their lifetime.
- `core/<feature>/`: services, HTTP repositories, models, background tasks, and polling monitors.
- `core/config/`: local configuration and the shared authenticated HTTP client.
- `core/services.py`: constructs the shared dependencies.
- `ui/`: dialogs, widgets, and Designer `.ui` sources; `resources.qrc`: resource source.
- `tests/`: unittest tests with mocked requests and QGIS/PyQt types.
- `Makefile`: checks, generation, and packaging; `metadata.txt`: declared QGIS support.

## Coding Conventions

- Use Python 3.12-compatible syntax and `qgis.PyQt` imports, not direct PyQt imports in handwritten code.
- Follow `pyproject.toml` for Black/isort and `.flake8` for lint rules. Their existing line limits differ;
  preserve the configuration rather than silently changing style across the repository.
- In new or edited handwritten Python files, use a single blank line between groups of statements
  that serve different purposes within a function or method. For example, separate setup, validation,
  and the main work when they form distinct steps. Keep closely related statements together.
- Use snake_case for Python functions/variables and PascalCase for classes. Preserve required QGIS hooks
  such as `initGui` and existing external JSON field names.
- In new or changed handwritten Python code, annotate parameters and return values of public functions
  and methods, including `-> None` where appropriate. Give callbacks explicit parameter and return types.
  Annotate attributes and local variables when their intended type is unclear, such as state initialized
  to `None` or empty collections whose element type matters. Let straightforward assignments use inference.
- Keep UI behavior in controllers/dialogs, business behavior in services, and HTTP calls in repositories.
- Inject services or clients where tests need to replace external behavior; reuse existing model parsers.
- Keep widgets and main-thread QGIS objects off background task `run()` paths. Return data through task
  completion/signals; update UI on the main thread.
- Cancel timers/requests/tasks on close or unload. Preserve generation checks that reject stale callbacks,
  particularly after changing users, filters, or the selected order.
- Edit `.ui`/`.qrc` sources and regenerate their `*_ui.py`/`resources.py` outputs. Avoid hand-editing generated code.
- Name test files `test_<feature>.py` and methods `test_<observable_behavior>`. Use unittest mocks and patches,
  not live user tokens or provider calls. Test cancellation, errors, and delayed responses as well as success.

## Safe Verification

Use `make test QGIS_PYTHON=/path/to/qgis-enabled-python` for credential-free tests.
`make check` checks formatting without rewriting it, runs lint/security checks, and runs tests.
Read [docs/development.md](docs/development.md) for setup, individual checks, and baseline failures.
Ordinary `.venv` Python may not include QGIS; installing the lint tools does not install QGIS.

## Safety and Approval

- Keep work local unless the user approves a specific external action. Obtain approval before commits,
  pushes, GitHub writes, deployments, destructive operations, or real provider effects.
- A skill's automatic commit/publish/close step and an issue label do not override this approval rule.
- Use fake requests for automated tests. Manual checkout/export tests can reach real backend/provider
  services; agree the target environment first and use only Stripe test payments.
- The plugin never needs Stripe, Printful, Resend, webhook, worker, or Supabase service-role secrets.
  Use a dedicated invited test account for agreed manual tests.
- Keep `config.json`, `.env`, signed URLs, access tokens, and customer data out of commits and shared logs.
- Package only the public project URL and publishable key for the target backend.
  Inspect release archives and never distribute session tokens or local configuration.
- Preserve ownership/authentication behavior, cancellation, safe tracking links, and user-data clearing.
- Coordinate changed backend response shapes with the backend repository; do not silently filter or
  reinterpret server errors to hide an incompatible interface.

## Agent Skills

### Issue Tracker

Use GitHub Issues in `JacobGeoGeek/qgis-atlaspress`; see [issue-tracker.md](docs/agents/issue-tracker.md).

### Triage Labels

Use the five agreed roles in [triage-labels.md](docs/agents/triage-labels.md).

### Domain Docs

One root context and decision records added when needed; see [domain.md](docs/agents/domain.md).

### Workflow

Use [workflow.md](docs/agents/workflow.md) for ask-matt skill routing or equivalent plain-English steps.
Skills are optional tools, not a dependency for building, testing, or understanding this repository.
