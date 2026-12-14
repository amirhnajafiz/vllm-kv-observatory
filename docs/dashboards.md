# Reading the dashboards

This page goes through every panel of the four dashboards. For each panel it says what to look
for, and what the panel tells you that you could not learn from a single vLLM metric.
`docs/story.md` uses the same panels to follow one problem from start to fix.

## How the dashboards are built

- **Each row asks one question.** The row title is the question, and the panels under it
  answer it.
- **One colour has one meaning everywhere.** Green is served from a cache, or healthy. Orange
  is computed, or waiting. Blue is the tiers below the GPU. Red is an error or a loss.
- **The Overview opens with six numbers.** They cover the whole time range and are coloured
  green, yellow or red, so the first glance gives a verdict.
- **Alert marks are off by default.** The "KV alerts" switch at the top draws them on every
  panel. The "Scenarios" switch marks the start and end of a scenario script.
- **Every panel has a description.** The `i` next to a title says what a bad shape looks
  like.

Two terms are used throughout:

- **Offered reuse** is the share of prompt tokens whose prefix an earlier request already
  sent. It is a property of the workload. vLLM cannot know it, so it comes from this
  repository's workload exporter.
- **Achieved reuse** is the share of prompt tokens that a cache really served. It comes from
  vLLM.

The screenshots come from the run described in `docs/story.md`: vLLM v0.32.0, Qwen3-0.6B, an
8192-token context and a GPU cache of 2.3 contexts, replaying 150 requests of 5 agent
sessions. "In the run" below means the baseline arm unless another arm is named.

## 1. Overview

![Overview dashboard](screenshots/overview-baseline.png)

The overview answers one question: is the KV cache doing its job for this workload?

### At a glance: the time range in six numbers

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Tokens served from cache | The share of prompt tokens the engine did not compute. In the run: 40 %. With a DRAM tier: 93 %. | The single number for "is the cache working". Low is only bad when the workload resends its history, so read it next to the offered line below. |
| Time to first token, p50 | The median wait for a first token. In the run: 13.4 minutes. | What a user feels. |
| Time in the queue, p50 | The median wait before scheduling. In the run: 10.6 minutes. | Next to the tile before it, this shows that nearly all of the wait is queue, not compute. |
| Prefill time, p50 | The median prefill of a request. In the run: 3.68 s. With a DRAM tier: 212 ms. | The cost of a cache miss for each request. This is the tile that turns green when reuse is fixed. |
| Longest queue | The most requests waiting at once. In the run: 114. | The size of the backlog, to compare with "Contexts that fit". |
| KV alerts firing | The number of this repository's alerts firing now. | Whether a known problem shape is present, without opening the alert list. |

### Serving health: how long do requests wait?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Time to first token | p50 and p99 over time. In the run, both climb in steps to 25 and 42 minutes. | When p50 and p99 climb together, every request is waiting, not a few unlucky ones. When only p99 climbs, some requests wait behind others. The shape separates an overloaded engine from a head-of-line problem. |
| Inter-token latency | p99 spikes against a flat p50. In the run, p50 stays low. | Once a request is in the batch, decoding is healthy. The pain is before the first token, so the cause is admission and prefill, not generation. |
| End to end latency | The same step shape as time to first token. | The whole request time is dominated by the wait for the first token. |
| Output tokens a second | A steady band (20 to 100 tokens a second in the run), and whether it ever drops to zero while requests wait. | An idle engine and a stalled engine look the same on throughput alone. A drop to zero with a queue would be a stall. |
| Running and waiting | The green line (running) against the orange line (waiting). In the run, waiting climbs past 100 while running stays near 1 to 5. | The engine can only keep a few requests in the batch because each one needs most of the GPU cache. Running at 0 with waiting above 0 would be the head-of-line wedge. |

### Capacity: how much history fits?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| GPU KV blocks | One number: 1180 in the run. | The size of the GPU cache in blocks, as the engine reports it. |
| GPU KV tokens | One number: 18880 in the run. | The same size in tokens. This is the number to compare with a session's history. |
| Contexts that fit | One number: 2.30 in the run. | How many full contexts the GPU cache holds at once. Near 2, five sessions cannot all keep their history. This number predicts the reuse loss before any request is sent. |
| GPU cache use | The share of blocks in use. In the run it sits at 80 to 90 %. | A cache that is always full while a queue waits means each admission evicts another session's history. High use is not a sign of a useful cache. |
| DRAM tier use | Empty without offloading. With offloading, the share of the DRAM tier in use. | Whether the first tier below the GPU has room. A full DRAM tier is what makes promotions from disk fail (see Tiers). |

### Reuse: is the history reused or computed again?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Reuse offered against achieved | The dashed red line (offered) against the thick green line (achieved). The shaded gap is reuse that was lost. The thin blue line is the part of the achieved reuse that came from the tiers. In the run, the workload offers 90 to 100 % and the engine achieves under 40 % for most of it. | This is the main panel of the repository. vLLM's own hit rate looks like a low number with no context. Next to the offered rate, it becomes a loss: the workload resent its history and the engine computed it again. No vLLM metric alone can show this. |
| Where prompt tokens came from | Prompt tokens a second by source: computed (orange), GPU cache hit (green), loaded from a tier (blue). In the run, mostly orange. With a DRAM tier, green and blue. | It turns the hit rate into work. The orange area is GPU time spent on prompt tokens. On a workload that resends its history, a mostly orange panel means the history is being recomputed. |
| Cached tokens by tier | Cached tokens a second by where they were: GPU, DRAM or disk. | With offloading, this shows which tier is paying back. A disk tier that is written but never appears here is cost without benefit. |

### Cost: what does a miss cost?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Prefill seconds a request | p50 and p95 of prefill time. In the run, 4 s and 5 s, flat. | The trace adds only a few hundred new tokens a turn, yet every request pays seconds of prefill. A flat line at "full context" cost is the signature of recomputed history. |
| Prefill tokens computed a second | Tokens the GPU computed (orange) against prompt tokens that arrived (white). In the run, the two lines overlap. With a DRAM tier, the orange line stays near zero. | The distance between the lines is what the caches saved. Lines that overlap mean the cache saved almost nothing. |

### Lab row (collapsed)

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Tokens computed that the workload had already sent | A line above zero. | The exact amount of wasted prefill, in tokens a second: tokens computed minus tokens that were new. It needs the workload exporter. |
| GPU power and utilisation | Utilisation and watts from dcgm-exporter. | What the recomputed tokens cost in GPU time and energy. |

## 2. Queue and head-of-line

![Queue dashboard](screenshots/queue-baseline.png)

This dashboard answers: why are requests waiting, and is the engine stuck or only busy?

### Stuck or busy: is the engine working while requests wait?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Running and waiting | The same pair of lines as on the overview, at a larger size. | The starting point: is there a queue, and is anything running. |
| Waiting by reason | The split of the queue between `capacity` (orange) and `deferred` (purple). In the run, the whole queue is `capacity`. In the disk tier arm, up to 83 requests are `deferred`. | The queue depth alone does not say why requests wait. `capacity` means no free GPU blocks. `deferred` means a request waits for its own KV to load from a tier. A `deferred` area that never drains points at the tiers, not at the GPU. |
| Engine idle with a queue | A red band. In the run, the bar is green all the way: the engine always works on something. | This panel combines three metrics into one state: requests wait, and no prompt token is computed, and no token is generated. Seconds of red are a stall. Minutes of red are the head-of-line wedge. It separates "slow" from "stuck" at a glance. |

### KV loads: do restored requests get scheduled?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| KV loads by stage | Requests waiting on a KV load, by stage: not started, in progress, finished but not scheduled. Empty without a connector. | Where loads pile up. A pile in "in progress" is a slow tier. A pile in "finished but not scheduled" is a scheduler problem. |
| Loads finished but not scheduled | A red area above 0 while running is 0. | The direct evidence of the wedge: KV has landed on the GPU, but the scheduler's scan stopped at a request in front whose load does not fit. No latency metric shows this cause. |

### Latency and pressure: what does the queue cost?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Queue time | p50, p95 and p99 of the wait before scheduling. In the run, they climb in steps to tens of minutes. | How much of the time to first token is queue. Here it is nearly all of it. |
| Time to first token | A heatmap. In the run, one band moves up from seconds to tens of minutes and stays there. | The distribution, not only its percentiles. One band that moves up means every request waits. Two bands would mean some requests hit the cache and some recompute, which percentile lines hide. |
| Output tokens a second | Whether the line goes flat at 0 while there is a queue. In the run, it never does. | A cross-check for the idle panel: throughput continued, so the queue is load, not a stall. |
| Preemptions | Bursts of preemptions a minute. In the run, zero. In the disk tier arm, 81 over the run. | Preemptions throw away KV that was already computed. Bursts appear when many sessions decode on full contexts together. |
| Admission rejections | Rejections a second, by reason. In the run, zero. | Whether the engine sheds load. Zero rejections with a long queue means nothing limits the queue, so clients time out before the engine refuses them. |

The same dashboard on the disk tier arm, where requests wait as `deferred`:

![Queue dashboard, disk tier arm](screenshots/queue-disk-tier.png)

## 3. Tiers

![Tiers dashboard](screenshots/tiers-disk-tier.png)

This dashboard answers: are the tiers below the GPU worth using? The screenshot is the disk
tier arm (a 1 GiB DRAM tier with a disk tier under it).

### Worth it: is restoring faster than computing again?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Restore rate against the break-even rate | The green line (restore) against the dashed orange line (break-even). In the disk tier arm, the disk restores at 200 to 300 MB/s, above a break-even of 100 to 200 MB/s. | The break-even line is the GPU's prefill rate expressed in KV bytes. Below it, reading KV from the tier is slower than computing it again. This turns "is my disk fast enough" into one comparison. |
| Lookup delay | p50 and p99 of a tier lookup. In the disk tier arm, the fs tier's async p99 reaches 10 s. | A lookup happens before any restore. A lookup that takes seconds delays a request even when it ends in a miss. A rising async delay under store load means lookups queue behind writes. |
| Tier read and write | Reads (green, up) and writes (orange, down). | When the tier is used and in which direction. Writes without later reads mean the tier stores KV that nobody comes back for. |

### Delivery: does restored KV reach the GPU?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Chunk hit ratio by tier | The share of looked-up chunks the tier held. In the disk tier arm, near 100 % for the fs tier. | The tier has the data. A hit ratio alone would call this tier healthy. The next three panels show that it is not. |
| Promotions and cascades in flight | Jobs moving KV up to DRAM (promotions) and down to disk (cascades). | How busy the tier machinery is, and whether promotions and cascades compete at the same moment. |
| Promotion allocation failures | A red line above 0. In the disk tier arm, up to 600 a second and 46,584 over the run. | Each failure is a restore that was read from disk and then dropped, because DRAM had no room for it. The disk did the work and the request got nothing. This is invisible in the hit ratio. |
| Promoted against loaded | Bytes promoted from the tiers (blue) against bytes loaded onto the GPU (green). In the disk tier arm, the blue line reaches 800 MB/s and the green line stays near zero: 364 GB read, 4.6 GB loaded. | The gap is KV that was promoted and never reached the GPU. It measures wasted tier I/O directly. |

### Price: what do the tiers cost?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Write amplification | Bytes written to the tier over the KV bytes of newly computed tokens. In the disk tier arm, it starts near 1 and climbs above 2. | Near 1 means each computed block is written once. Above 1 means blocks that are already on disk are written again, which wears the device and competes with reads. |
| DRAM tier use | The share of the DRAM tier in use. In the disk tier arm, pinned at 100 %. | A full DRAM tier next to promotion failures means the tier under the GPU is too small for the sessions it serves. |

The same dashboard on the DRAM tier arm. The DRAM tier serves every load, so the disk is only
written and never read: there is no restore line, no promotion and no failure.

![Tiers dashboard, DRAM tier arm](screenshots/tiers-dram-tier.png)

### Lab row (collapsed)

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Tier device throughput and busy share | The tier's disk in node_exporter's view. | Whether a slow restore is a saturated device (busy near 100 %) or a software limit (device idle). |
| Tier footprint | Bytes and files in the fs tier directory. | A line that only grows: the fs tier never evicts, so it fills the disk. |

## 4. Workload (lab)

![Workload dashboard](screenshots/workload-baseline.png)

This dashboard shows what the client sent. The engine sees none of it. It needs this
repository's workload exporter, so it only works in the lab.

### Arrivals: what does the trace send?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Offered requests a second | The arrival rate on the trace's clock. In the run, up to 1 request a second for the first 8 minutes, then nothing. | The trace finished sending long before the engine finished serving. Compared with the overview's throughput, it shows the engine falling behind in real time. |
| Offered prompt tokens a second | Prompt tokens a second, split into reusable (green, blue) and new (orange). In the run, the area is almost all reusable. | The load in tokens, not requests. An agent request is cheap if its prefix is cached and expensive if it is not, so this split is the real demand on the cache. |
| Active sessions | Sessions with a recent call. In the run, 5, then 4, then 1. | How many histories compete for the GPU cache at once. Compare it with "Contexts that fit" on the overview: 5 sessions against 2.3 contexts. |
| Prompt length | A heatmap of prompt tokens. In the run, one band at the top bucket. | Almost every prompt is close to the context limit, which is typical of an agent that resends its history each turn. |
| Output length | A heatmap of output tokens. In the run, spread from 20 to 1000. | Outputs are short next to prompts, so serving cost is dominated by prefill, and therefore by the cache. |

### Reuse: what does the trace offer a cache?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Offered reuse by scope | Reuse from the same session (green) against reuse across sessions (blue). In the run, all of it is green. | Where the reuse comes from. Same-session reuse needs the session's own history to stay cached. Cross-session reuse (a shared system prompt) survives eviction much better. This workload has only the fragile kind. |
| Distinct tokens a session against the GPU cache | Three numbers. In the run: the cache holds 19K tokens, the median session has sent 17K, and the largest 24K. | One session nearly fills the cache, and the largest does not fit at all. This single comparison explains the whole run: the cache cannot keep two histories, so sessions evict each other. |

### After a run: what was replayed, and how long did each request wait?

| Panel | What to look for | What it tells you |
| --- | --- | --- |
| Built file attributes | The attribute table of the replayed file. | The trace's fixed properties (calls a session, distinct tokens, duration, input sizes), so a screenshot of a run records what was replayed. |
| Time to first token against arrival (after a run) | One point for each request: arrival time against time to first token. In the run, a rising line up to 17 minutes. | A percentile hides the order of requests. Here the order is the result: each request waits longer than the one before it, which is a queue that never drains. A wedge would show as a step, and cache misses as a second cloud above the first. |

The same dashboard on the serial order arm, where the engine keeps up:

![Workload dashboard, serial order arm](screenshots/workload-serial-order.png)
