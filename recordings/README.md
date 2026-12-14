# Recordings

Each scenario snapshots Prometheus into `recordings/<scenario>-<time>/` when it ends, and
appends one line to `attempts.tsv`, whether the problem reproduced or not. The snapshot
directories are large: keep them out of git (they are ignored) and attach them to a release,
or use git LFS.

To show a recorded run with the engine off:

```bash
make up
make show REC=recordings/order_thrash-20261204T120000Z
```

Then pick the **Recording** datasource in the dashboard's Prometheus variable, and set the
time range to the run (its annotations are in the live Grafana only; `attempts.tsv` has the
time).

## The reuse comparison of 2026-12-14

Four recordings hold the run of `docs/story.md`: the same 150 weka requests against four
engines. Each directory is the Prometheus data of one arm, with the client's per-request
results beside it in `requests.json`.

| Recording | Arm |
| --- | --- |
| `reuse-baseline-20261214T180000Z` | GPU prefix cache only |
| `reuse-dram-tier-20261214T180000Z` | 16 GiB DRAM tier |
| `reuse-disk-tier-20261214T180000Z` | 1 GiB DRAM tier and a disk tier |
| `reuse-serial-order-20261214T180000Z` | baseline engine, sessions one after another |

Set the time range to 18:00 to 18:30 UTC on 2026-12-14, and "KV bytes a token" on the Tiers
dashboard to 114688. For the "Time to first token against arrival" panel, copy the arm's
`requests.json` to `results/latest.requests.json`.
