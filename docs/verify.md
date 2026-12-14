# Verify first

The repository was written on a machine without a GPU. The answers below come from a first run on
a test host (4x Quadro RTX 6000, driver 550, vLLM v0.32.0 from pip, no Docker). Rows still open need
the compose stack on the GPU host.

| # | Assumption | How to check | Answer |
| --- | --- | --- | --- |
| 1 | The metric names and labels in `tests/metric_names.py` exist on the pulled image | `make metrics` writes `docs/metrics_v0.32.0.txt` and `docs/metrics_diff.md`. From then on `pytest` checks dashboards and rules against the scrape, not the built-in list | done: `docs/metrics_v0.32.0.txt` is a scrape of an engine with the tiered offload connector; no expected name is missing. The tiering series only appear with `"spec_name": "TieringOffloadingSpec"` in the connector config (now in `serve.sh`) |
| 2 | `vllm bench serve --dataset-name timed_trace` and `--timed-trace-chunk-hash-size`, `--timed-trace-sec-multiplier` exist | Checked in the pip wheel of v0.32.0 (ibm2): all three exist, with `--timed-trace-label-*` options besides | done |
| 3 | `kv_load_failure_policy` and its values | Checked in the pip wheel of v0.32.0 (ibm2): a top-level field of `KVTransferConfig`, `recompute` or `fail`, default `fail`. `serve.sh` puts it at the top level of `--kv-transfer-config`, which is right. Set `KV_LOAD_FAILURE_POLICY=recompute` in `.env` | done |
| 4 | Whether `kv_offload_tiering_read_time_total` is wall time or summed thread time | Compare `kvobs:restore_mb_per_s` with node_exporter's read rate of the tier device during `restore_churn`. Note the result in the "Restore rate" panel description in `grafana/dashboards.py` | open |
| 5 | The residency histograms and the KV events publisher | Checked on the pip wheel of v0.32.0 (ibm2): `--kv-cache-metrics` and `--kv-cache-metrics-sample` exist; `--kv-events-config` exists; events are maps tagged by `type` inside an array batch, as `exporters/kv_events_collector.py` reads them. Not yet run against a live engine | done (flags, layout) |
| 6 | The wedge reproduces on the unpatched image with the `demo` preset | `make scenario-hol_wedge`, up to three tries, then lower `GPU_BLOCKS` and raise `CONCURRENCY`. Every try is logged in `recordings/attempts.tsv` | open: three tries on the test host did not wedge (see `recordings/attempts.tsv`). Loads either failed to find DRAM room and fell back to recompute, or finished and were scheduled. Next: the compose stack on the GPU host |

Also unverified, found while building:

- Checked: the `vllm bench serve` detailed result keys `ttfts` and `errors` exist and
  `workloads/results.py` reads them (150 of 150 requests of a weka replay).
- Checked: `vllm/patches/0001-skip-unfit-loads.patch` applies to the pip-installed v0.32.0
  (`patch --dry-run`, with line offsets). The image build is not yet run.
- The dcgm-exporter tag in `compose.yaml` (pick one that matches the host driver).
- `blkio_config.device_read_bps` limits the fs tier's reads under cgroup v2 on the host
  (`slow_restore`). Reads served from the page cache are not limited.

Found on the test host:

- The default PyPI wheel of v0.32.0 is built for CUDA 13 and fails on driver 550 ("NVIDIA
  driver too old"). Install `vllm==0.32.0+cu129` from `https://wheels.vllm.ai/0.32.0/cu129`.
  The compose image is not affected when the host driver supports CUDA 13.
- Turing GPUs run Qwen3-0.6B in fp16 with the Triton attention backend at about 800 prompt
  tokens a second. A weka `small` replay with the `demo` preset queues for minutes, so TTFT
  grows with arrival time.
- With `max_model_len` 8192 the swe files keep almost all reuse (0.997): the 22K tool block
  does not fit, so `low_reuse` has nothing to show on the `demo` preset.
- weka files match the reference attributes only with `--turns 32` (now in `lib.sh` and
  `build_size.sh`).
- In the four-arm run of `docs/story.md`, `vllm:kv_offload_cpu_cache_usage_perc` stayed near 0
  on the arm with a 16 GiB DRAM tier, although 8.7 GB of KV went through that tier and 66 GB
  were loaded back from it. On the 1 GiB arm it sat at 100 %. What the gauge counts is not
  settled; do not read a low value as an unused tier.
- On the same run the disk tier restored above the break-even rate, while the earlier
  `hol_wedge` tries restored below it. The tier directory is on a network file system and the
  page cache probably served the reads, so neither number describes a real disk.
