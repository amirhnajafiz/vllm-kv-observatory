# vLLM KV-cache Observatory

Grafana dashboards for the decisions vLLM's KV cache makes, public agent workloads to replay
against it, and one command per known KV-cache problem.

vLLM's KV cache decides what to keep on the GPU, what to restore from a slower tier, and who
is served next. The usual serving dashboards (latency, throughput, queue length, cache use)
do not show those decisions, and on agent workloads they cost a lot. On a trace of Claude
Code sessions, 93 % of prompt tokens repeat a prefix an earlier request sent, but a stock
engine on one 24 GB GPU serves 9 % of them from its cache.

Measured on vLLM v0.32.0 with `Qwen/Qwen3-4B-Instruct-2507` on one RTX A5000. Other versions
are unverified.

![The overview dashboard on a baseline run](docs/screenshots/overview-baseline.png)

A smaller run that anyone can repeat is written up in `docs/story.md`. Four engines replayed
the same 150 agent requests. The baseline computed 678K prompt tokens. With a DRAM tier under
the GPU, or with the sessions sent in another order, the engine computed 77K. The dashboards
show which of the four is which, and why.

## The problems

| Id | Problem | Scenario |
| --- | --- | --- |
| P1 | Head-of-line wedge: the scheduler's waiting scan stops at a request whose KV load does not fit, while a request behind it holds the blocks | `hol_wedge` |
| P2 | Arrival order evicts the cache it needs: each admission evicts the history of the sessions behind it | `order_thrash`, contrast `order_ok` |
| P3 | Everything found is restored, at any price: a disk hit is restored even when the GPU would compute it sooner | `slow_restore` |
| P4 | A wait has no price and no end: deferred requests poll every step, fs lookups queue behind stores | `slow_restore` |
| P5 | A landed promotion is evicted before it is used | `lost_promotion` |
| P6 | Blind re-store: blocks already on disk are written again, and the fs tier never evicts | `restore_churn` |
| P7 | Preemption bursts when many sessions decode on full contexts | dashboard 2 |

`low_reuse` is the control: a workload with little to reuse, where the engine is not at fault.

## What is here

| Part | Where |
| --- | --- |
| Importable dashboards (overview, queue and head-of-line, tiers) | `dist/dashboards/` after `make export`; sources in `grafana/dashboards.py` |
| Lab dashboard (the workload) | `grafana/dashboards/kvobs-4-workload.json` |
| The stack: vLLM, Prometheus, Grafana, exporters | `compose.yaml`, `vllm/serve.sh`, `prometheus/` |
| Workloads: fetch, build, attributes, replay | `workloads/` |
| Exporters: workload, tier, KV events (optional) | `exporters/` |
| Alerts and their test | `prometheus/rules/alerts.yml`, `prometheus/rules/tests.yml` |
| Problem scenarios | `scenarios/`, `make scenario-<name>` |
| The case study: one problem from the first red number to a fix | `docs/story.md` |
| How to read every panel, with screenshots | `docs/dashboards.md` |
| The talk: what to show and say, step by step | `docs/talk.md` |
| What is verified and what is still open | `docs/verify.md` |
| Recorded runs and how to show them | `recordings/README.md` |

## Use the dashboards on your own vLLM

1. `make export` (or take the files from a release).
2. In Grafana: Dashboards, New, Import, upload `dist/dashboards/kvobs-1-overview.json`, and
   pick the Prometheus that scrapes your vLLM's `/metrics`. Repeat for `kvobs-2` and `kvobs-3`.

Only `vllm:` series are used. Without offloading, the tier panels show "No data" and their
descriptions say what enables them. The "Reuse offered against achieved" panel shows the
achieved lines on any deployment. The offered line needs this repository's workload exporter.

## Run the lab (Linux host, one NVIDIA GPU)

```bash
cp .env.example .env              # pick the a5000 or the demo preset
make up                           # Prometheus :9090, Grafana :3000 (admin/admin)
make engine PROFILE=gpu           # or PROFILE=offload for the DRAM and disk tiers
make metrics                      # first run: saves /metrics and diffs the names (docs/verify.md)

uv sync --extra workloads         # tokenizers, pyarrow, huggingface_hub for fetch and build
make fetch                        # weka, swe and exg into workloads/raw (weka is 1.5 GB)
make build SIZE=small MAX_LEN=8192
make attributes
make replay FILE=workloads/built/weka-s5-l8192-t32.trace.jsonl SIZE=small
```

Scenarios start their own engine and clean up afterwards. Run one at a time:

```bash
make scenario-order_thrash        # P2: offered reuse far above achieved
make scenario-order_ok            # the same calls, sessions one after another
make scenario-low_reuse           # the control
make scenario-hol_wedge           # P1: a full queue and an idle engine
make scenario-slow_restore        # P3/P4: needs TIER_DEVICE and root for the throttle
make scenario-lost_promotion      # P5
make scenario-restore_churn       # P6
make show REC=recordings/<run>    # replay a recorded run with the engine off
```

The fixed arm for P1: `vllm/patches/0001-skip-unfit-loads.patch` makes the scheduler skip a
request whose load does not fit instead of ending its scan.
`docker compose --profile vanilla --profile fixed up -d` serves the unpatched engine on 8000
and the patched one on 8001. Dashboard 2 shows both, by job.

## Develop

```bash
uv sync --group dev
make test      # pytest, dashboards match their generator, promtool test rules
make lint
make import-test   # imports dist/ into the running Grafana
```

Edit dashboards in `grafana/dashboards.py`, then run `make dashboards`. Changes saved from
Grafana's UI are overwritten.

## Design notes

- The dashboards are generated by `grafana/dashboards.py`. That way every query carries the
  same variable filters. `tests/test_dashboards.py` checks the rules the importable
  dashboards keep: `vllm:` series only outside the Lab rows, no fixed datasource, every
  query filtered, every metric name known.
- `kvobs_session_distinct_tokens` uses the label `stat` (`p50`, `max`), not `quantile`.
  Prometheus reserves `quantile` for summaries.
- Dashboard 4 gets the built file's attributes from a gauge, `kvobs_workload_attribute`,
  published by the workload exporter. Only the after-run "TTFT against arrival" panel uses
  Infinity. It reads `results/latest.requests.json`, written by `workloads/results.py` and
  served by the `files` service.
- `build.py` names the three agent workloads `weka`, `swe` and `exg` (also `d17`, `d16`,
  `d18`). `--serial` sends the sessions one after another, for `order_ok`.
- The KV events collector writes hourly gzipped JSON lines under `recordings/events/`.
- `kvobs_kv_bytes_per_token` is published by the tier exporter as well, from
  `KV_BYTES_PER_TOKEN`. The break-even rules then work while no replay runs. The rules take
  `max()` over the two sources.
