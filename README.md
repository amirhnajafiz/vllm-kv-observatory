<div align="center">

# vLLM KV-cache Observatory

**See what your vLLM KV cache is deciding, and what those decisions cost.**

Grafana dashboards, alerts, replayable agent workloads and one-command problem scenarios.

[![CI](https://github.com/amirhnajafiz/vllm-kv-observatory/actions/workflows/ci.yml/badge.svg)](https://github.com/amirhnajafiz/vllm-kv-observatory/actions/workflows/ci.yml)
![vLLM](https://img.shields.io/badge/vLLM-v0.32.0-6f42c1)
![Grafana](https://img.shields.io/badge/Grafana-12.2-f46800)
![Prometheus](https://img.shields.io/badge/Prometheus-3.5-e6522c)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue)](LICENSE)

[Quick start](#quick-start) · [Dashboards](#dashboards) · [Run the lab](#run-the-lab) · [Case study](docs/story.md) · [Panel guide](docs/dashboards.md)

![The overview dashboard on a baseline run](docs/screenshots/overview-baseline.png)

</div>

## Why

vLLM's KV cache decides what stays on the GPU, what is restored from a slower tier, and who is
served next. The usual serving dashboards (latency, throughput, queue length, cache use) do not
show those decisions. On agent workloads, where every turn resends the session's history, they
can cost a lot.

In a replay of 150 recorded coding-agent requests, 93 % of prompt tokens repeated a prefix that
an earlier request had sent:

| Setup | Served from cache | Prompt tokens computed | Prefill time, p50 |
| --- | ---: | ---: | ---: |
| GPU prefix cache only | 40 % | 678K | 3.68 s |
| Plus a DRAM tier | **93 %** | **77K** | **0.21 s** |
| GPU cache only, sessions in serial order | **93 %** | **78K** | **0.17 s** |

Same requests, same model. The [case study](docs/story.md) shows how the dashboards tell these
apart, including a disk-tier setup that looked fastest while delivering about 1 % of what it
read.

> Measured with vLLM v0.32.0 and `Qwen/Qwen3-0.6B`, an 8192-token context and a GPU KV cache
> limited to 2.3 contexts. Absolute numbers depend on your hardware. Other vLLM versions are
> unverified.

## Quick start

Add the dashboards to the Grafana that already watches your vLLM. No exporter or agent is needed.

```bash
git clone https://github.com/amirhnajafiz/vllm-kv-observatory.git
cd vllm-kv-observatory
make export                       # writes dist/dashboards/
```

In Grafana, open **Dashboards → New → Import**, upload
`dist/dashboards/kvobs-1-overview.json`, and pick the Prometheus that scrapes your vLLM
`/metrics`. Repeat for `kvobs-2` and `kvobs-3`.

The panels query `vllm:` series. Tier panels show "No data" without KV offloading, and each
panel description says what enables it. The "offered reuse" line needs the
[workload exporter](exporters/workload_exporter.py), which only runs alongside a replay.

## Dashboards

| Dashboard | Question it answers |
| --- | --- |
| **1. Overview** | Is the cache doing its job for this workload? |
| **2. Queue and head-of-line** | Why are requests waiting, and is the engine stuck or only busy? |
| **3. Tiers** | Are the tiers below the GPU worth using? |
| **4. Workload** (lab only) | What did the client send, and how much of it was reusable? |

Each row asks one question, one colour has one meaning everywhere, and every panel describes
what a bad shape looks like. See the [panel guide](docs/dashboards.md).

### Alerts

| Alert | Fires when |
| --- | --- |
| `KvHeadOfLineWedge` | Requests wait and no token is produced |
| `KvLoadsStranded` | Finished KV loads wait while nothing runs |
| `KvReuseWasted` | The workload offers far more prefix reuse than the cache serves |
| `KvRestoreSlowerThanRecompute` | A tier restores KV slower than the GPU could compute it |
| `KvPromotionsFailing` | Promotions from a tier find no DRAM room |
| `KvWriteAmplification` | Tiers write much more KV than was newly computed |

Rules are in [prometheus/rules/](prometheus/rules/), with `promtool` tests.

## Architecture

```mermaid
flowchart LR
    T[Public agent traces] -->|fetch, build| R[Replay client]
    R -->|requests| V[vLLM]
    V <--> D[(DRAM and disk tiers)]
    V -->|/metrics| P[Prometheus]
    R -->|offered reuse| P
    E[Tier, node and DCGM exporters] --> P
    P --> G[Grafana dashboards]
    P --> A[Alert rules]
```

## Run the lab

The lab runs the whole stack on one machine and reproduces known KV-cache problems.

### Requirements

- Linux with an NVIDIA GPU
- Docker with Compose and the NVIDIA Container Toolkit
- `make` and [uv](https://docs.astral.sh/uv/)

### Configure

```bash
cp .env.example .env
```

| Preset | Model | Context | Use it for |
| --- | --- | ---: | --- |
| `reference` (default) | `Qwen/Qwen3-4B-Instruct-2507` | 40960 | A GPU with 24 GB or more |
| `demo` | `Qwen/Qwen3-0.6B` | 8192 | A smaller cache, scenarios in minutes |

Settings you may want to change in `.env`:

| Variable | Meaning |
| --- | --- |
| `MODEL`, `MAX_LEN` | Model and context length |
| `GPU_BLOCKS` | GPU KV cache size; `auto` or a block count |
| `CPU_BYTES`, `SHM_SIZE` | DRAM tier size, and container shared memory (at least 2 GiB more) |
| `KV_BYTES_PER_TOKEN` | Depends on the model; used for the break-even rate |
| `DISK_DIR` | Disk tier directory. **Scenarios delete its contents**, so give it its own directory |
| `TIER_DEVICE` | Block device under `DISK_DIR`, needed only by `slow_restore` |
| `HF_TOKEN`, `HF_CACHE` | Hugging Face access and model cache |

> [!WARNING]
> The stack is for a trusted lab network. It publishes its ports on all interfaces, Grafana
> starts with `admin`/`admin`, and the Prometheus admin API is enabled. Change the password and
> restrict access before running it on a shared or public host.

### Start and replay

```bash
make up                           # Grafana :3000, Prometheus :9090
make engine PROFILE=gpu           # or PROFILE=offload for the DRAM and disk tiers

uv sync --extra workloads
make fetch                        # downloads public traces (the largest is 1.5 GB)
make build SIZE=small MAX_LEN=8192
make attributes
make replay FILE=workloads/built/weka-s5-l8192-t32.trace.jsonl SIZE=small

make down                         # stop everything
```

Run `make help` to list every target.

### Problem scenarios

Each scenario starts its own engine, replays a workload, snapshots Prometheus into
`recordings/` and cleans up. Run one at a time.

```bash
export PYTHON="uv run python"     # lets scenarios build missing workloads
make scenario-order_thrash
```

| Id | Problem | Scenario |
| --- | --- | --- |
| P1 | **Head-of-line wedge:** the scheduler stops its waiting scan at a request whose KV load does not fit, while a request behind it holds the blocks | `hol_wedge` |
| P2 | **Arrival-order thrash:** each admission evicts the history of the sessions behind it | `order_thrash`, contrast `order_ok` |
| P3 | **Restore at any price:** a disk hit is restored even when computing it would be faster | `slow_restore` |
| P4 | **Unbounded waits:** deferred requests poll every step, and lookups queue behind stores | `slow_restore` |
| P5 | **Lost promotion:** a promotion is evicted before it is used | `lost_promotion` |
| P6 | **Blind re-store:** blocks already on disk are written again, and the disk tier never evicts | `restore_churn` |
| P7 | **Preemption bursts:** many sessions decode on full contexts at once | watch dashboard 2 |
| — | **Control:** a workload with little to reuse, where the engine is not at fault | `low_reuse` |

Reproduction depends on hardware and timing. In particular, the P1 wedge has
[not reproduced yet](docs/verify.md).

### Compare with a patched scheduler

[One small patch](vllm/patches/0001-skip-unfit-loads.patch) makes the scheduler skip a request
whose load does not fit instead of ending its scan. Run the stock and patched engines side by
side, on ports 8000 and 8001:

```bash
docker compose --profile vanilla --profile fixed up -d
```

Each engine asks for one GPU and, by default, 90 % of its memory. Compose may give both the same
device, so pin them to different GPUs or lower `GPU_MEMORY_UTILIZATION`.

### Recorded runs

Each scenario also appends its result to `recordings/attempts.tsv`. The `recordings/` directory
is local and ignored by git. To show a recorded run with the engine off:

```bash
make up
make show REC=recordings/<run>
```

Then pick the **Recording** datasource in the dashboard's Prometheus variable and set the time
range to the run.

## Repository layout

| Path | Contents |
| --- | --- |
| [grafana/](grafana/) | Dashboard generator, generated JSON, export and import test |
| [prometheus/](prometheus/) | Scrape config, recording rules, alerts and their tests |
| [exporters/](exporters/) | Workload, tier and KV events (optional) exporters |
| [workloads/](workloads/) | Fetch, build, describe and replay traces |
| [scenarios/](scenarios/) | One script for each problem |
| [vllm/](vllm/) | Engine launch script and the scheduler patch |
| [docs/](docs/) | [Case study](docs/story.md) · [panel guide](docs/dashboards.md) · [talk run sheet](docs/talk.md) · [verification status](docs/verify.md) |

## Development

```bash
uv sync --group dev
make test          # pytest, dashboard drift check, promtool rule tests
make lint
make dashboards    # regenerate after editing grafana/dashboards.py
make import-test   # import dist/ into the running Grafana
```

Dashboards are generated from [grafana/dashboards.py](grafana/dashboards.py), so every query
carries the same variable filters. Edit the generator, not the JSON or the Grafana UI.
[Tests](tests/test_dashboards.py) check that the importable dashboards use only `vllm:` series
outside their Lab rows, name no fixed datasource and reference known metrics.

## Contributing

Issues and pull requests are welcome, especially results from other GPUs, models and vLLM
versions. Please run `make test` and `make lint` first.

## Credits

The workloads are built from public traces. Their sources and licences are listed in
[workloads/sources.json](workloads/sources.json).

## License

Licensed under the [Apache License 2.0](LICENSE). The public traces keep their own licences.
