# The story: finding a KV-cache problem, and fixing it

This page follows one problem from the first red number to a fix, using only the dashboards
of this repository. It is the case study behind the talk (`docs/talk.md`). Every number here
was measured; nothing is estimated.

## The setup

- **Engine:** vLLM v0.32.0, `Qwen/Qwen3-0.6B`, 8192-token context, one 24 GB Quadro RTX 6000.
  The GPU KV cache is set to 1180 blocks, which is 18,880 tokens, or 2.3 full contexts (the
  `demo` preset).
- **Workload:** the weka `small` file. It holds 150 requests from 5 recorded coding-agent
  sessions. Each request resends its session's history, so 93 % of all prompt tokens repeat a
  prefix that an earlier request already sent.
- **Method:** the same 150 requests were replayed against four engines, one on each GPU of the
  same host, each with its own Prometheus. Only one thing differs between the engines.

| Arm | What differs |
| --- | --- |
| Baseline | Nothing. The GPU prefix cache only, sessions interleaved as recorded. |
| DRAM tier | A 16 GiB DRAM tier under the GPU, large enough for every session's history. |
| Disk tier | A 1 GiB DRAM tier with a disk (fs) tier under it. |
| Serial order | The baseline engine, with the sessions sent one after another. |

Every arm generated the same 65.7K output tokens and finished all 150 requests without an
error, so the arms did the same work.

## 1. Find: the overview says something is wrong

![Overview of the baseline arm](screenshots/overview-baseline.png)

Open the Overview dashboard on the baseline. The first row gives the verdict before any graph
is read:

- **Tokens served from cache: 40 %.** The engine computed 60 % of the prompt tokens.
- **Prefill time, p50: 3.68 s.** Each request pays seconds of prefill.
- **Time in the queue, p50: 10.6 minutes**, and the longest queue was 114 requests.

A standard serving dashboard shows the same latency and the same queue, and the natural
conclusion is "the GPU is too small, add GPUs". The **Reuse offered against achieved** panel
shows why that conclusion is wrong. The dashed line is what the workload offered: 90 to
100 %. The green line is what the engine achieved: mostly under 40 %. The shaded gap is
history that the engine had already computed, threw away, and computed again. The
`KvReuseWasted` alert fired.

So the problem is not a lack of compute. The engine is spending its compute on work it had
already done.

## 2. Diagnose: why the cache cannot keep the history

![Workload of the baseline arm](screenshots/workload-baseline.png)

The Workload dashboard explains the gap with three numbers in one panel, **Distinct tokens a
session against the GPU cache**:

- The GPU cache holds **19K** tokens.
- The median session has sent **17K** distinct tokens, and the largest **24K**.

One session's history is as large as the whole cache. The Overview's **Contexts that fit**
says the same thing from the engine's side: **2.3**. Five sessions take turns, and each
admission evicts the history of a session that will be back within seconds. **Offered reuse
by scope** adds the last piece: all of the reuse is within a session. There is no shared
system prompt that would survive the eviction.

The bottom panel shows the result for a user. Each request waits longer than the one before
it, up to 17 minutes. The queue never drains.

![Queue of the baseline arm](screenshots/queue-baseline.png)

The Queue dashboard rules out the other explanations. The engine is never idle while requests
wait, every waiting request waits for `capacity`, and there are no preemptions and no
rejections. The engine is busy, not stuck. It is busy recomputing.

## 3. Fix: keep the history somewhere

The diagnosis gives two ways to stop the recomputation. Both were tested.

### Fix A: give the evicted history a place to go (DRAM tier)

![Overview of the DRAM tier arm](screenshots/overview-dram-tier.png)

With a DRAM tier under the GPU, evicted KV is kept in host memory and loaded back when its
session returns. The same dashboard, the same requests, the same arrival order:

- **Tokens served from cache: 93 %.** The green line now sits on the dashed line. The engine
  achieves all the reuse the workload offers. The thin blue line shows that about half of it
  comes back from the tier.
- **Prefill time, p50: 212 ms**, down from 3.68 s.
- The engine computed **77K** prompt tokens instead of **678K**: 8.8 times less prefill work.

### Fix B: change the order (serial sessions)

![Overview of the serial order arm](screenshots/overview-serial-order.png)

The serial arm uses the baseline engine with no tier at all. The sessions are sent one after
another, so a session's history is still on the GPU when its next request arrives. The engine
again serves 93 % of prompt tokens from cache and computes 78K tokens. This arm proves the
point of the diagnosis: the baseline lost its reuse through the order of admissions, not
through a lack of GPU memory.

Its latency (a median first token in 0.17 s) is not comparable with the other arms. Sending
sessions one at a time spreads the same requests over 28 minutes instead of 8, so the engine
is never overloaded.

### The numbers

| | Baseline | DRAM tier | Disk tier | Serial order |
| --- | --- | --- | --- | --- |
| Prompt tokens served from cache | 40 % | 93 % | 80 % | 93 % |
| Prompt tokens computed | 678K | 77K | 230K | 78K |
| Prefill time, p50 | 3.68 s | 0.21 s | 1.41 s | 0.17 s |
| Time to first token, median (client) | 693 s | 450 s | 324 s | 0.17 s |
| Time to first token, mean (client) | 614 s | 408 s | 274 s | 0.48 s |
| Time to finish all 150 requests | 1421 s | 1089 s | 902 s | 1696 s (paced by the trace) |
| Longest queue | 114 | 101 | 99 | 0 |
| Alerts that fired | `KvReuseWasted` | `KvReuseWasted` (warm-up only) | `KvPromotionsFailing` | none |

The latency tiles on the dashboards are estimates from vLLM's histogram buckets, so they
differ a little from the client's own measurements in this table.

## 4. Check the fix: what the dashboards say is left

The DRAM tier removed the recomputation, but requests still wait minutes. The dashboards say
why, and it is a different problem now:

- **Prefill time** is green. Computing prompts is no longer the cost.
- **Time in the queue** is still red, and **Waiting by reason** is still `capacity`.
- **Contexts that fit** is still 2.3. Only two or three requests can decode at once, and this
  GPU generates about 40 tokens a second for each.

The remaining queue is a real capacity limit: the workload asks for more concurrent contexts
than the GPU cache holds. That is the point where "add GPU memory" becomes the right answer.
Before the fix it was the wrong one, and the dashboards are what tells the two apart.

## 5. A fix that looks right and is not: the disk tier

![Tiers of the disk tier arm](screenshots/tiers-disk-tier.png)

The disk arm finished first, so on a latency dashboard it looks like the best option. The
Tiers dashboard shows that the disk had almost nothing to do with it:

- **Worth it?** Yes. The disk restored at 200 to 300 MB/s, above the break-even rate, and its
  chunk hit ratio was near 100 %. By these two panels the tier is healthy.
- **Delivery?** No. **Promoted against loaded** shows up to 800 MB/s read from disk and almost
  nothing loaded onto the GPU. Over the run the engine read **364 GB** from disk and loaded
  **4.6 GB**. **Promotion allocation failures** counts 46,584 promotions that found no room in
  the 1 GiB DRAM tier, and **DRAM tier use** is pinned at 100 %. `KvPromotionsFailing` fired.
- **Price?** Write amplification climbs from 1 to above 2: blocks already on disk are written
  again.

Only 3 % of this arm's prompt tokens came from the tiers. Its speed came from the GPU prefix
cache, which served 77 % of prompt tokens, against 40 % on the baseline.

![Queue of the disk tier arm](screenshots/queue-disk-tier.png)

The Queue dashboard shows what changed: up to 83 requests waited as `deferred`, on their own
KV load, instead of taking GPU blocks. Why that raised the GPU hit rate is not yet explained.
A likely cause is that deferring requests changes the order of admissions, which the serial
arm shows is what matters. This is the open question the talk ends on.

The lesson of this arm: a tier can have a perfect hit ratio and a fast disk, and still deliver
1 % of what it reads. Only the delivery panels show it.

## Reproduce it

The four arms need the `demo` preset in `.env` and the weka `small` files:

```bash
make fetch
make build SIZE=small MAX_LEN=8192
python workloads/build.py weka --sessions 5 --turns 32 --max-len 8192 --serial
```

Then one arm at a time on a single GPU:

| Arm | Engine | Replay |
| --- | --- | --- |
| Baseline | `make engine PROFILE=gpu` | `make replay FILE=workloads/built/weka-s5-l8192-t32.trace.jsonl` |
| DRAM tier | `make engine PROFILE=offload CPU_BYTES=17179869184` | the same file |
| Disk tier | `make engine PROFILE=offload CPU_BYTES=1073741824` | the same file |
| Serial order | `make engine PROFILE=gpu` | `make replay FILE=workloads/built/weka-s5-l8192-t32-serial.trace.jsonl` |

Set `KV_LOAD_FAILURE_POLICY=recompute` in `.env` for the two tier arms. Run `make down`
between arms. Each interleaved arm takes 15 to 25 minutes on this GPU, and the serial arm 28.

The measured run used four GPUs of one host at the same time, with one Prometheus for each
arm, and vLLM installed from pip in place of the compose image (`docs/verify.md` explains
why). Its Prometheus data is kept as four recordings; `recordings/README.md` says how to
show them.
