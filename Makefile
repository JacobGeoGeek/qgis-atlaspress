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
ZIP_PATH := $(DIST_DIR)/$(PLUGIN_NAME).zip
RSYNC := rsync
BACKEND_CONFIG ?=
PACKAGE_PYTHON ?= python3
RESOURCES_QRC := resources.qrc
RESOURCES_PY := resources.py
UI_FILES := $(shell find ui -name "*.ui")
UI_PY_FILES := $(UI_FILES:.ui=_ui.py)

PACKAGE_FILES := __init__.py atlas_press.py metadata.txt resources.py
PACKAGE_DIRS := controllers core ui

.PHONY: help install-dev format format-check lint scan test check designer resources ui clean-dist package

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
	@echo "  make package      Build a plugin zip (optional BACKEND_CONFIG=public-config.json)"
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

# Preserve literal paths and pass them to the recipe through the environment.
unexport BACKEND_CONFIG PACKAGE_PYTHON
package: export ATLASPRESS_BACKEND_CONFIG := $(value BACKEND_CONFIG)
package: export ATLASPRESS_PACKAGE_PYTHON := $(value PACKAGE_PYTHON)
package: resources ui
	@set -eu; \
		stage=$$(mktemp -d); \
		trap 'rm -rf "$$stage"' EXIT; \
		plugin_dir="$$stage/$(PLUGIN_NAME)"; \
		mkdir "$$plugin_dir"; \
		cp -P $(PACKAGE_FILES) "$$plugin_dir/"; \
		$(RSYNC) -a --include '*/' --include '*.py' --exclude '*' \
			--prune-empty-dirs $(PACKAGE_DIRS) "$$plugin_dir/"; \
		for directory in $(PACKAGE_DIRS); do \
			if [ ! -d "$$plugin_dir/$$directory" ]; then \
				echo "Missing runtime directory in package: $$directory" >&2; \
				exit 1; \
			fi; \
		done; \
		links=$$(find "$$plugin_dir" -type l -print); \
		if [ -n "$$links" ]; then \
			echo "Symbolic links are not allowed in the plugin package." >&2; \
			exit 1; \
		fi; \
		if [ -n "$$ATLASPRESS_BACKEND_CONFIG" ]; then \
			"$$ATLASPRESS_PACKAGE_PYTHON" core/config/config.py "$$ATLASPRESS_BACKEND_CONFIG" \
				"$$plugin_dir/backend.json"; \
		fi; \
		(cd "$$stage" && zip -qr "$(PLUGIN_NAME).zip" "$(PLUGIN_NAME)"); \
		mkdir -p "$(DIST_DIR)"; \
		mv "$$stage/$(PLUGIN_NAME).zip" "$(ZIP_PATH)"
	@echo "Created $(ZIP_PATH)"
