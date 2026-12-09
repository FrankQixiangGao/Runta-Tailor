# Every command for this project, in one place.  Run `make` to list them.
#
# Each target is just the plain commands underneath it, so you can also copy
# and run those by hand.

PYTHON := .venv/bin/python

.PHONY: help setup build mock mock-no-provider live dev test

help:  ## List the commands
	@grep -E '^[a-z-]+:.*##' Makefile | awk -F ':.*## ' '{printf "  make %-18s %s\n", $$1, $$2}'

setup:  ## First time: install the Python and page dependencies
	python3 -m venv .venv
	$(PYTHON) -m pip install -e ".[dev]"
	cd frontend && npm install

build:  ## Build the page (React) into public/, which the backend serves
	cd frontend && npm run build

mock: build  ## Demo with no keys and no network: http://localhost:5178
	MOCK_MODE=1 $(PYTHON) -m backend.server

mock-no-provider: build  ## Mock demo of the "add a model provider" screen
	MOCK_MODE=1 MOCK_NO_PROVIDER=1 $(PYTHON) -m backend.server

live: build  ## Real Runta + Anthropic calls (needs .env; creates a billable runtime)
	$(PYTHON) -m backend.server

dev:  ## Page with live reload (run `make mock` in another terminal first)
	cd frontend && npm run dev

test:  ## All checks: backend tests, page type check, page tests
	$(PYTHON) -m pytest
	cd frontend && npm run typecheck && npm test
