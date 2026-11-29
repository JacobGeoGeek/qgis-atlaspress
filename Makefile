VENV := .venv
PYTHON := $(VENV)/bin/python
QGIS_PYTHON ?= python3
PIP := $(VENV)/bin/pip
BLACK := $(VENV)/bin/black
ISORT := $(VENV)/bin/isort
FLAKE8 := $(VENV)/bin/flake8
BANDIT := $(VENV)/bin/bandit
DETECT_SECRETS := $(VENV)/bin/detect-secrets
RCC ?= rcc
PYUIC ?= pyuic6
DESIGNER ?= /opt/homebrew/bin/designer
PLUGIN_NAME := AtlasPress
DIST_DIR := dist
PACKAGE_DIR := $(DIST_DIR)/$(PLUGIN_NAME)
ZIP_PATH := $(DIST_DIR)/$(PLUGIN_NAME).zip
RSYNC := rsync
RESOURCES_QRC := resources.qrc
RESOURCES_PY := resources.py
UI_FILES := $(shell find ui -name "*.ui")
UI_PY_FILES := $(UI_FILES:.ui=_ui.py)

PACKAGE_EXCLUDES := \
	--exclude "docs" \
	--exclude "AGENTS.md" \
	--exclude "CLAUDE.md" \
	--exclude "CONTEXT.md" \
	--exclude ".DS_Store" \
	--exclude "__MACOSX" \
	--exclude "__pycache__" \
	--exclude "*.pyc" \
	--exclude "*.pyo" \
	--exclude ".git" \
	--exclude ".github" \
	--exclude ".gitignore" \
	--exclude ".venv" \
	--exclude ".venv-*" \
	--exclude ".vscode" \
	--exclude ".pytest_cache" \
	--exclude ".mypy_cache" \
	--exclude ".ruff_cache" \
	--exclude ".idea" \
	--exclude "dist" \
	--exclude "build" \
	--exclude "tests" \
	--exclude "Makefile" \
	--exclude "requirements-dev.txt" \
	--exclude "pyproject.toml" \
	--exclude ".flake8" \
	--exclude ".env" \
	--exclude ".python-version" \
	--exclude "config.example.json" \

.PHONY: help install-dev format format-check lint scan test check designer resources ui clean-dist package package-config-check

help:
	@echo "Available targets:"
	@echo "  make install-dev  Install development dependencies into .venv"
	@echo "  make format       Sort imports and format Python code"
	@echo "  make format-check Check formatting without rewriting files"
	@echo "  make lint         Run Flake8 checks"
	@echo "  make scan         Run Bandit and detect-secrets"
	@echo "  make test         Run offline tests with QGIS_PYTHON"
	@echo "  make check        Run format-check, lint, scan, and test (no formatting writes)"
	@echo "  make designer     Open Qt Designer"
	@echo "  make resources    Compile Qt resources into resources.py"
	@echo "  make ui           Compile Qt Designer .ui files into Python"
	@echo "  make package-config-check  Validate packaged plugin configuration"
	@echo "  make package      Build a QGIS plugin zip in dist/"
	@echo "  make clean-dist   Remove built package artifacts"

install-dev:
	$(PIP) install -r requirements-dev.txt

format:
	$(ISORT) .
	$(BLACK) .

format-check:
	$(ISORT) --check-only .
	$(BLACK) --check .

lint:
	$(FLAKE8) .

scan:
	$(BANDIT) -r . -x ./.venv,./.venv-*,./dist,./build,./.git,./.vscode
	@echo "Secret candidates are report-only; review the results even when this command succeeds."
	$(DETECT_SECRETS) scan --no-verify --exclude-files '(^\.venv/|^dist/|^build/|^\.git/|^\.vscode/|\.DS_Store$$)'

test:
	@"$(QGIS_PYTHON)" -c 'import qgis.core; import qgis.PyQt' || (printf '%s\n' 'Set QGIS_PYTHON to a Python executable with QGIS and its Qt libraries.' >&2; exit 1)
	QT_QPA_PLATFORM=offscreen "$(QGIS_PYTHON)" -m unittest discover -s tests -v

check: format-check lint scan test

designer:
	$(DESIGNER)

resources: $(RESOURCES_PY)

$(RESOURCES_PY): $(RESOURCES_QRC)
	$(RCC) -g python -o $(RESOURCES_PY) $(RESOURCES_QRC)
	sed -E 's/^from (PySide6|PyQt6) import/from qgis.PyQt import/' $@ > $@.tmp
	mv $@.tmp $@

ui: $(UI_PY_FILES)

%_ui.py: %.ui
	$(PYUIC) $< -o $@
	sed 's/^from PyQt6 import/from qgis.PyQt import/' $@ > $@.tmp
	mv $@.tmp $@

clean-dist:
	rm -rf $(DIST_DIR)

package-config-check:
	@test -f config.json || (echo "config.json is required for packaging" && exit 1)
	@grep -Eq '"baseUrl"' config.json && grep -Eq '"accessToken"' config.json || \
		(echo "config.json requires baseUrl and accessToken" && exit 1)
	@if grep -Eq '"(serviceRoleKey|secretKey)"' config.json; then \
		echo "config.json must not contain server-side secrets"; \
		exit 1; \
	fi

package: package-config-check clean-dist resources ui
	mkdir -p $(PACKAGE_DIR)
	$(RSYNC) -a ./ $(PACKAGE_DIR)/ $(PACKAGE_EXCLUDES)
	cd $(DIST_DIR) && zip -r $(PLUGIN_NAME).zip $(PLUGIN_NAME) \
		-x "*.DS_Store" \
		-x "*__MACOSX*" \
		-x "*__pycache__*" \
		-x "*.pyc" \
		-x "*.pyo"
	@echo "Created $(ZIP_PATH)"
