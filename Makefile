# Makefile for GlowSync
# Targets: make build, make install, make uninstall
# Usage:
#   make install           # installs to $(HOME)/.local/share/GlowSync (no sudo)
#   make install PREFIX=/opt  # installs to /opt/GlowSync (sudo required)
#   make uninstall         # removes installed files

PREFIX ?= $(HOME)/.local/share
PROJECT_DIR ?= .
APP_ID := pl.septicwolf818.GlowSync
ICON_DIR := $(HOME)/.local/share/icons/hicolor/scalable/apps

.PHONY: all build install uninstall help

all: help

build:
	@echo "== build step =="

install: build
	@echo "== installing to $(PREFIX) ..."
	@rm -rf "$(PREFIX)/GlowSync"
	@mkdir -p "$(PREFIX)/GlowSync"
	@python3 -m venv "$(PREFIX)/GlowSync/.venv"
	@. "$(PREFIX)/GlowSync/.venv/bin/activate" && pip install -e $(PROJECT_DIR)
	@mkdir -p "$(PREFIX)/GlowSync/data"
	@cp "$(PROJECT_DIR)/data/glowsync.svg" "$(PREFIX)/GlowSync/data/"
	@. "$(PREFIX)/GlowSync/.venv/bin/activate" && pip install polib -q && python3 "$(PROJECT_DIR)/scripts/deploy_mo.py" "$(PROJECT_DIR)/po/pl.po" "$(PREFIX)/GlowSync/locale/pl/LC_MESSAGES"
	@mkdir -p $(HOME)/.local/share/applications "$(ICON_DIR)"
	@cat "Makefile.desktop.tpl" | sed 's|@@PREFIX@@|$(PREFIX)|g' > "$(HOME)/.local/share/applications/$(APP_ID).desktop"
	@desktop-file-validate "$(HOME)/.local/share/applications/$(APP_ID).desktop"
	@cp "$(PROJECT_DIR)/data/glowsync.svg" "$(ICON_DIR)/$(APP_ID).svg"
	@gtk-update-icon-cache -f "$(HOME)/.local/share/icons/hicolor" >/dev/null 2>&1 || true
	@update-desktop-database "$(HOME)/.local/share/applications" >/dev/null 2>&1 || true
	@echo "== Installed to $(PREFIX)"

uninstall:
	@echo "== uninstalling ..."
	@rm -rf "$(PREFIX)/GlowSync"
	@rm -f "$(HOME)/.local/share/applications/$(APP_ID).desktop"
	@rm -f "$(ICON_DIR)/$(APP_ID).svg"
	@gtk-update-icon-cache -f "$(HOME)/.local/share/icons/hicolor" >/dev/null 2>&1 || true
	@update-desktop-database "$(HOME)/.local/share/applications" >/dev/null 2>&1 || true
	@echo "== Uninstalled."

help:
	@echo "Targets:"
	@echo "  build  - Build step"
	@echo "  install - Install ($(PREFIX)/GlowSync default)"
	@echo "  uninstall - Remove installed files"
	@echo ""
	@echo "To install to /opt: sudo make install PREFIX=/opt"
