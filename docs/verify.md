# Verify first

Nothing below has been checked yet: the repository was written on a machine without a GPU.
Work through the list on the GPU host in step 1, and write each answer here.

| # | Assumption | How to check | Answer |
| --- | --- | --- | --- |
| 1 | The metric names and labels in `tests/metric_names.py` exist on the pulled image | `make metrics` writes `docs/metrics_v0.32.0.txt` and `docs/metrics_diff.md`. From then on `pytest` checks dashboards and rules against the scrape, not the built-in list | open |
| 2 | `vllm bench serve --dataset-name timed_trace` and `--timed-trace-chunk-hash-size`, `--timed-trace-sec-multiplier` exist | `docker compose --profile replay run --rm --entrypoint vllm replay bench serve --help \| grep timed` | open |
| 3 | `kv_load_failure_policy` and its values | `grep -rn kv_load_failure_policy $(python -c 'import vllm,os;print(os.path.dirname(vllm.__file__))')` in the image. If present, set `KV_LOAD_FAILURE_POLICY=recompute` in `.env`. `serve.sh` puts it at the top level of `--kv-transfer-config`: move it if the release reads it elsewhere | open |
| 4 | Whether `kv_offload_tiering_read_time_total` is wall time or summed thread time | Compare `kvobs:restore_mb_per_s` with node_exporter's read rate of the tier device during `restore_churn`. Note the result in the "Restore rate" panel description in `grafana/dashboards.py` | open |
| 5 | The residency histograms (`--kv-cache-metrics-sample`) and the KV events publisher | `vllm serve --help \| grep -E 'kv-cache-metrics\|kv-events'`. For events, check the message layout in `vllm/distributed/kv_events.py` against the docstring of `exporters/kv_events_collector.py` | open |
| 6 | The wedge reproduces on the unpatched image with the `demo` preset | `make scenario-hol_wedge`, up to three tries, then lower `GPU_BLOCKS` and raise `CONCURRENCY`. Every try is logged in `recordings/attempts.tsv` | open |

Also unverified, found while building:

- The `vllm bench serve` detailed result keys `ttfts` and `errors`, and that their order
  follows the trace (`workloads/results.py`).
- `vllm/patches/0001-skip-unfit-loads.patch` applies to the pip-installed v0.32.0 in the
  image (`docker compose --profile fixed build`). The patch carries context from the
  project it comes from. `patch` tolerates offsets but not changed context lines.
- The dcgm-exporter tag in `compose.yaml` (pick one that matches the host driver).
- `blkio_config.device_read_bps` limits the fs tier's reads under cgroup v2 on the host
  (`slow_restore`). Reads served from the page cache are not limited.
