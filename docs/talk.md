# The demo, in six steps

Live: the `demo` preset and the `mid` workloads. The `big` runs are shown from recordings
(`make show REC=...`, datasource "Recording").

Before the talk: `make up`, the `mid` files built (`make build SIZE=mid MAX_LEN=8192` and
`python workloads/build.py weka --sessions 20 --turns 64 --max-len 8192 --serial`), and one
recording of each scenario (`recordings/attempts.tsv`).

1. **Healthy serving.** Dashboard 1, Serving health row, on a `small` replay: latency and
   throughput look fine. This is all the standard dashboards show.
2. **What an agent workload is.** Dashboard 4: sessions resend their history. On weka, 93 %
   of the prompt tokens were sent before (offered reuse by scope, the attributes table).
3. **The gap.** `make scenario-order_thrash`, dashboard 1: offered 93 %, achieved 9 %. Tokens
   by source are almost all `local_compute`. The engine recomputes what it had minutes ago.
   `KvReuseWasted` fires.
4. **It is a decision, not capacity.** `make scenario-order_ok`: the same engine, cache and
   requests, sent in another order. The achieved line rises to the offered line.
5. **The wedge.** Dashboard 2 on the `hol_wedge` recording: a full queue, running at 0,
   `completed_waiting` above 0, the "Engine idle with a queue" timeline red,
   `KvHeadOfLineWedge` firing. Then the fixed arm on 8001 beside it.
6. **A disk slower than the GPU.** Dashboard 3 on `slow_restore`: the restore rate falls under
   the break-even line, requests wait `deferred`, and the TTFT heatmap moves up. Close on what
   an observable KV cache makes possible.

The honest slide: `low_reuse` (swe). Offered and achieved are both near 54 %. With nothing to
reuse, none of this helps.

Warning to repeat on stage: the raw swe trace shares exactly 344 blocks between consecutive
calls (the tool definitions) and nothing after. Present it as a full-context, low-reuse
stress workload, not as "Claude Code on SWE-bench".
