# vLLM KV-cache Observatory. `make help` lists the targets.
SHELL := /bin/bash
-include .env
export

PY ?= $(shell command -v uv >/dev/null && echo "uv run python" || echo python3)
PROMTOOL ?= $(shell command -v promtool || echo "docker run --rm -v $(CURDIR)/prometheus:/p -w /p --entrypoint promtool prom/prometheus:v3.5.0")
PROFILE ?= gpu
SIZE ?= small
MAX_LEN ?= 40960
SCENARIOS := hol_wedge order_thrash order_ok slow_restore lost_promotion restore_churn low_reuse

.PHONY: help up down engine stop metrics fetch build attributes replay show dashboards export test lint rules-test import-test $(addprefix scenario-,$(SCENARIOS))

help:
	@grep -E '^[a-z_%-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | sort

up: ## Prometheus, Grafana and the exporters (no engine)
	docker compose up -d

engine: ## start vLLM: make engine PROFILE=gpu|offload
	docker compose --profile $(PROFILE) up -d

down: ## stop everything
	docker compose --profile gpu --profile offload --profile fixed --profile recording --profile events down

metrics: ## save the engine's /metrics to docs/ and diff the names against tests/metric_names.py
	curl -fsS http://127.0.0.1:8000/metrics > docs/metrics_v0.32.0.txt
	$(PY) tests/metric_names.py --diff docs/metrics_v0.32.0.txt | tee docs/metrics_diff.md

fetch: ## download the three agent traces into workloads/raw
	$(PY) workloads/fetch.py weka-cc-traces swebench-cc-traces agent-traces-v2

build: ## build the three workloads: make build SIZE=small|mid|big MAX_LEN=...
	PYTHON="$(PY)" workloads/build_size.sh $(SIZE) $(MAX_LEN)

attributes: ## the attribute table of every built file
	$(PY) workloads/attributes.py workloads/built/*.trace.jsonl

replay: ## replay a built file: make replay FILE=workloads/built/... [SEC_MULT=1]
	@test -n "$(FILE)" || (echo "make replay FILE=workloads/built/<file>.trace.jsonl" && exit 2)
	docker compose --profile replay run --rm --name kvobs-replay -e SIZE=$(SIZE) -e PROFILE=$(PROFILE) \
	  -e SEC_MULT=$${SEC_MULT:-1} replay $(FILE)

scenario-%: ## run one problem scenario: make scenario-hol_wedge
	bash scenarios/$*.sh

show: ## serve a recorded run on :9091 (Grafana datasource "Recording"): make show REC=recordings/<run>
	@test -d "$(REC)" || (echo "make show REC=recordings/<run>" && exit 2)
	REC=$(abspath $(REC)) docker compose --profile recording up -d --force-recreate prometheus-recording

dashboards: ## write grafana/dashboards/*.json from grafana/dashboards.py
	$(PY) grafana/dashboards.py

export: dashboards ## write dist/dashboards in import form
	$(PY) grafana/export.py

rules-test: ## promtool test of the recording and alert rules
	cd prometheus/rules && $(PROMTOOL) check rules recording.yml alerts.yml && $(PROMTOOL) test rules tests.yml

import-test: export ## import dist/ into the running Grafana
	$(PY) grafana/import_test.py --grafana $${GRAFANA_URL:-http://127.0.0.1:3000} --prometheus http://prometheus:9090

test: ## unit tests, the dashboard checks and the rules test
	$(PY) -m pytest -q
	$(PY) grafana/dashboards.py --check
	$(MAKE) rules-test

lint:
	$(PY) -m ruff check .
	bash -n vllm/serve.sh workloads/replay.sh workloads/build_size.sh scenarios/*.sh
