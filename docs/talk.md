# The talk: run sheet

The talk follows one problem from the first red number to a fix. `docs/story.md` is the full
case study with every number; this page is what to show, in what order, and what to say.

**The one sentence to leave behind:** a KV cache makes decisions, and you cannot fix what
those decisions cost until a dashboard shows them.

## Before the talk

- The four recorded arms are in `recordings/reuse-*-20261214T180000Z/`. Show one with
  `make up` and `make show REC=recordings/<arm>`, then pick the **Recording** datasource and
  set the time range to 18:00 to 18:30 UTC on 2026-12-14 (`recordings/README.md`).
- For a live run, use the `demo` preset and the weka `small` files (`docs/story.md`,
  "Reproduce it"). One interleaved arm takes 15 to 25 minutes, so start it before the talk
  and keep the recordings as the fallback.
- Screenshots of every step are in `docs/screenshots/`, for slides or if the network fails.

## The steps

| # | Step | Show | Say |
| --- | --- | --- | --- |
| 1 | The usual view | Overview, baseline arm, only the "Serving health" row. | "This is what every serving dashboard shows: latency is up and the queue is long. The usual answer is to add GPUs." |
| 2 | The verdict | The "At a glance" row. | "40 % of prompt tokens came from the cache. Prefill takes 3.7 seconds a request. Something is being computed that should not be." |
| 3 | The gap | "Reuse offered against achieved". | "The dashed line is what the workload offered: over 90 %. The green line is what the engine achieved. The red area is work it had already done and did again. vLLM cannot draw the dashed line, because it does not know what the client resends." |
| 4 | What an agent workload is | Workload dashboard: "Offered reuse by scope", then "Distinct tokens a session against the GPU cache". | "An agent resends its whole history each turn. One session is 17 to 24 thousand tokens. The GPU cache holds 19 thousand. Five sessions take turns evicting each other." |
| 5 | Busy, not stuck | Queue dashboard, baseline arm. | "The engine is never idle. Every request waits for capacity. It is busy recomputing." |
| 6 | The fix | Overview, DRAM tier arm. Switch the Prometheus variable so the same panels redraw. | "Same requests, same order, one change: evicted history goes to host memory. 93 % from cache, the green line sits on the dashed line, prefill falls from 3.7 seconds to 0.2." |
| 7 | It was a decision | Overview, serial order arm. | "No tier at all. The same requests, one session after another: also 93 %. The baseline did not lack memory. It lost its cache through the order of admissions." |
| 8 | What is left | DRAM tier arm: "Time in the queue" and "Contexts that fit". | "Requests still wait. Now prefill is green and the wait is capacity: 2.3 contexts fit. This is when adding GPU memory is the right answer. Before the fix it was the wrong one." |
| 9 | The fix that fools you | Tiers dashboard, disk tier arm: "Chunk hit ratio", then "Promoted against loaded" and "Promotion allocation failures". | "This arm finished first. Its disk is fast and its hit ratio is 100 %. And it read 364 GB to deliver 4.6. Forty-six thousand restores were thrown away because the memory tier above the disk was full." |
| 10 | Close | The numbers table of `docs/story.md`. | "Four engines did the same work. One computed 678 thousand prompt tokens, another 77 thousand. None of the standard panels tells them apart. These do." |

## Questions to expect

- **Is this specific to vLLM?** The panels use vLLM's metric names. The idea (offered reuse
  against achieved reuse, restore rate against the break-even rate) applies to any engine
  with a prefix cache and a tier below it.
- **Can I use the dashboards without your lab?** Yes. Dashboards 1 to 3 use only `vllm:`
  series and import into any Grafana (`make export`). Only the dashed "offered" line and the
  Workload dashboard need the workload exporter.
- **Why did the disk arm finish first?** Not explained yet. Up to 83 requests waited as
  `deferred` instead of taking GPU blocks, and the GPU hit rate rose to 77 %. Deferring
  probably changes the order of admissions. Say that it is an open question.
- **How big is the model?** Small, on purpose: Qwen3-0.6B on a 24 GB GPU from 2018, with the
  cache limited to 2.3 contexts. The limit is chosen to match the reference setup (Qwen3-4B
  with a 40K context on a 24 GB GPU). The absolute latencies are not the point; the ratio
  between the arms is.

## What not to claim

- The head-of-line wedge (`hol_wedge`) did not reproduce in three tries
  (`recordings/attempts.tsv`). Do not show it as observed. The Queue dashboard's panels for
  it are built and tested against synthetic series only.
- The serial arm's latency is not comparable with the others: it spreads the requests over
  28 minutes instead of 8. Use it for the reuse number only.
- The swe trace at an 8192-token context keeps almost all of its reuse (0.997), so it is not
  a low-reuse control at this size (`docs/verify.md`).
- The README's "93 % offered, 9 % achieved" figure is from the reference setup (Qwen3-4B on
  an RTX A5000). The run in `docs/story.md` measured 93 % offered and 40 % achieved.
