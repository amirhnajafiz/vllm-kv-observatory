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
