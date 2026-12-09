# The demo against a moksha checkout: build moksha from it, put its Python
# SDK in .venv, run `moksha dev`, and start the runs the README talks about.
#
#   make setup     once (and after pulling moksha): build it, install the SDK,
#                  DuckDB and dbt
#   make dev       the server and this project's workers; leave it running
#   make help      everything else
#
# moksha's checkout is ../moksha unless you say otherwise:
#   make build MOKSHA_SRC=~/src/moksha

MOKSHA_SRC ?= ../moksha
MOKSHA     := $(CURDIR)/bin/moksha
VENV       := $(CURDIR)/.venv
PYTHON     := $(VENV)/bin/python
# The venv's Python: dbt (shop/dbt) runs on 3.10 to 3.13, and the workers
# compile the dbt project with it. make venv PY=python3.12 for another.
# uv's 3.13 when uv is there (it downloads it if need be), else python3.13 on PATH.
PY         ?= $(or $(shell uv python find 3.13 2>/dev/null),python3.13)
# Where moksha dev listens, and where the other targets find it:
#   make dev ADDR=127.0.0.1:7080, then make daily ADDR=127.0.0.1:7080
ADDR       ?= 127.0.0.1:7070
URL        := http://$(ADDR)
CLI        := "$(MOKSHA)"
# `moksha dev` runs the workers with the python3 it finds on PATH: the venv's.
WITH_VENV  := PATH="$(VENV)/bin:$$PATH" VIRTUAL_ENV="$(VENV)"

# Inputs, with the README's days as defaults: make close DAY=2026-10-20
DAY   ?= 2026-10-01
FROM  ?= 2026-10-01
TO    ?= 2026-10-16
MONTH ?= 2026-10
BY    ?= ana
# The branch the runs go on (moksha's --branch): make daily DAY=.. BRANCH=pr-1.
# Empty: main.
BRANCH ?=
ON     := $(if $(BRANCH),--branch $(BRANCH))
# What make analytics and make models build: dbt's select syntax (tag:daily, +customers).
SELECT ?=
SDK_RELEASE ?= v0.2.3

.DEFAULT_GOAL := help
.PHONY: help setup build build-quick venv sdk sdk-release deps dev open daily daily-sql backfill backfill-close \
        close approve month returns return stop settlement vendor analytics models versions published lint test reset

help: ## what each target does
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  \033[1m%-15s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- setup -------------------------------------------------------------------

setup: build sdk deps ## build moksha, install its SDK, DuckDB and dbt into .venv

# What `moksha version` says: the checkout's `git describe` (v0.2.1-8-geba6e11,
# -dirty with uncommitted changes), as releases set it. Without these flags a
# plain go build says the default written in cmd/version.go.
PKG := github.com/alper/moksha/cmd
GO_BUILD = cd "$(MOKSHA_SRC)" && go build -o "$(MOKSHA)" -ldflags "\
  -X $(PKG).Version=$$(git describe --tags --always --dirty) \
  -X $(PKG).CommitSHA=$$(git rev-parse --short HEAD) \
  -X $(PKG).BuildDate=$$(date -u +%Y-%m-%dT%H:%M:%SZ)" .

build: ## build moksha from ../moksha (MOKSHA_SRC=), web UI included, into bin/
	@test -d "$(MOKSHA_SRC)" || { echo "no moksha checkout at $(MOKSHA_SRC); make build MOKSHA_SRC=<path>"; exit 1; }
	cd "$(MOKSHA_SRC)" && go generate ./internal/webui
	$(GO_BUILD)
	@"$(MOKSHA)" version

build-quick: ## the same without rebuilding the web UI (Go changes only)
	@test -d "$(MOKSHA_SRC)" || { echo "no moksha checkout at $(MOKSHA_SRC); make build MOKSHA_SRC=<path>"; exit 1; }
	$(GO_BUILD)
	@"$(MOKSHA)" version

venv: $(PYTHON)
$(PYTHON):
	$(PY) -m venv "$(VENV)"

deps: venv ## DuckDB (SQL steps, dbt models) and dbt-duckdb (compiles shop/dbt) into .venv
	@"$(PYTHON)" -c 'import sys; sys.exit(sys.version_info >= (3, 14))' || \
	  { echo ".venv is Python $$("$(PYTHON)" -V | cut -d' ' -f2) and dbt needs 3.13 or older: delete .venv, then make setup"; exit 1; }
	"$(PYTHON)" -m pip install --quiet --disable-pip-version-check "duckdb>=1.1" "dbt-duckdb>=1.9"

sdk: venv ## install the SDK from ../moksha into .venv (again after SDK changes)
	"$(PYTHON)" -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps "$(MOKSHA_SRC)/sdk/python"

sdk-release: venv ## back to the released SDK (SDK_RELEASE=v0.2.3)
	"$(PYTHON)" -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps \
	  "git+https://github.com/alpaaaca/moksha@$(SDK_RELEASE)#subdirectory=sdk/python"

# --- running -------------------------------------------------------------------

dev: ## moksha dev: the server, the web UI and this project's workers (Ctrl-C stops)
	@test -x "$(MOKSHA)" || { echo "no bin/moksha yet: make setup"; exit 1; }
	$(WITH_VENV) "$(MOKSHA)" dev --listen $(ADDR)

open: ## the web UI in your browser
	open $(URL)

daily: ## one day's revenue: make daily DAY=2026-10-01 [BRANCH=pr-1]
	$(CLI) start --server $(URL) $(ON) daily --param day=$(DAY) --wait

daily-sql: ## the same in SQL steps (DuckDB): make daily-sql DAY=2026-10-01
	$(CLI) start --server $(URL) $(ON) daily_sql --param day=$(DAY) --wait

backfill: ## daily over a range, reporting what was reused: make backfill FROM=.. TO=.. [BRANCH=pr-1]
	$(CLI) replay --server $(URL) $(ON) daily --param day=$(FROM)..$(TO)

backfill-close: ## close every day of a range (the history close needs): FROM=.. TO=.. [BRANCH=]
	$(CLI) replay --server $(URL) $(ON) daily_close --param day=$(FROM)..$(TO)

close: ## close one day; an odd one waits for approval (Signals): make close DAY=2026-10-17
	$(CLI) start --server $(URL) $(ON) daily_close --param day=$(DAY)

approve: ## answer a run waiting for approval: make approve RUN=<run id> [BY=ana]
	@test -n "$(RUN)" || { echo "which run? make approve RUN=<run id>"; exit 1; }
	$(CLI) signal --server $(URL) $(RUN) approve --data '{"by": "$(BY)"}'

month: ## the month's close and report: make month MONTH=2026-10
	$(CLI) start --server $(URL) month_end --param month=$(MONTH) --wait

returns: ## start watch_returns, the loop (Loops)
	$(CLI) start --server $(URL) watch_returns

return: ## drop a return into the shop's inbox for watch_returns to pick up
	@f=data/shop/returns/inbox/$$(date -u +%Y-%m-%d-%H%M%S).json; \
	  echo '{"order_id": 50012, "sku": "MS-02", "qty": 1, "reason": "defective"}' > $$f; echo "wrote $$f"

stop: ## stop a loop: make stop RUN=<run id>
	@test -n "$(RUN)" || { echo "which run? make stop RUN=<run id>"; exit 1; }
	$(CLI) signal --server $(URL) $(RUN) stop

settlement: ## ask the provider for a day's settlement, wait for its callback: make settlement DAY=2026-10-03 [WAIT=30]
	$(CLI) start --server $(URL) $(ON) settlement --param day=$(DAY) $(if $(WAIT),--param wait_minutes=$(WAIT)) --wait

vendor: venv ## the stand-in payment provider: makes exports, calls back [DELAY=10] [SILENT=1: never calls back]
	"$(PYTHON)" -m shop.vendor --server $(URL) $(if $(DELAY),--delay $(DELAY)) $(if $(SILENT),--silent)

analytics: ## bring the shop's data in and build the dbt models: make analytics [SELECT=tag:daily]
	$(CLI) start --server $(URL) $(ON) shop_analytics $(if $(SELECT),--param select=$(SELECT)) --wait

models: ## the dbt build on its own, model by model: make models [SELECT=+customers]
	$(CLI) start --server $(URL) $(ON) analytics $(if $(SELECT),--param select=$(SELECT)) --wait

versions: ## a dataset's latest versions: make versions DATASET=mart.daily_revenue [BRANCH=pr-1]
	@test -n "$(DATASET)" || { echo "which dataset? make versions DATASET=<name>"; exit 1; }
	$(CLI) versions --server $(URL) $(ON) $(DATASET)

published: ## where publish_dashboard put the dashboards (main's, and each branch's)
	@find .published -name dashboard.html 2>/dev/null || echo "nothing published yet: close a day (make close)"

# --- other -------------------------------------------------------------------

lint: venv ## moksha's lint: the pipelines' code and the SQL steps' files
	"$(PYTHON)" -m moksha.lint

test: venv ## the pipelines, SQL steps and dbt models tested without a server
	"$(PYTHON)" tests/test_shop.py
	"$(PYTHON)" tests/test_sql_dbt_branches.py

reset: ## forget every run and data version (deletes .moksha/; stop make dev first)
	@printf "Delete .moksha/ (all runs, the catalog and data versions)? [y/N] "; read a; \
	  [ "$$a" = y ] && rm -rf .moksha && echo "deleted .moksha/" || echo "kept it"
