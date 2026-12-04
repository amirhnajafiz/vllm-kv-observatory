"""What the workload offered, as Prometheus series: the engine cannot know it, so a sidecar says it.

    python exporters/workload_exporter.py workloads/built/weka-s20-l8192-t64.trace.jsonl \
        --sec-mult 1 --size mid --profile gpu --preset demo --port 9105

Started by replay.sh at the same moment as the client, with the same file and time
multiplier, it walks the trace on the trace's clock (a row is sent at timestamp x
multiplier) and publishes on /metrics:

    kvobs_offered_requests_total{workload}                requests the trace has sent so far
    kvobs_offered_prompt_tokens_total{workload}           their prompt tokens
    kvobs_offered_reusable_tokens_total{workload,scope}   of those, tokens whose leading blocks an
                                                          earlier request sent; scope session or
                                                          cross_session
    kvobs_offered_new_tokens_total{workload}              the rest
    kvobs_sessions_active{workload}                       sessions with a call in the last 60 s
    kvobs_session_distinct_tokens{workload,stat}          distinct tokens a session sent, stat p50 and max
    kvobs_kv_bytes_per_token                              constant, from the model config
    kvobs_run_info{workload,size,profile,preset}          1 while the run is on
    kvobs_workload_attribute{workload,attribute}          the numeric columns of attributes.py

Reuse is counted with the same rule as workloads/attributes.py (leading blocks first sent by
an earlier request, in arrival order), so the live total ends at the table's number.
"""

import argparse
import json
import os
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "workloads"))

import attributes  # noqa: E402
import promtext  # noqa: E402

ACTIVE_WINDOW_S = 60.0
DTYPE_BYTES = {"bfloat16": 2, "float16": 2, "half": 2, "float32": 4, "float": 4, "float8": 1, "fp8": 1}


def kv_bytes_per_token(config, dtype_bytes=None):
    """2 x layers x KV heads x head dim x bytes of a value, from a Hugging Face config.json dict."""
    text = config.get("text_config") or config
    layers = int(text["num_hidden_layers"])
    heads = int(text.get("num_key_value_heads") or text["num_attention_heads"])
    head_dim = int(text.get("head_dim") or int(text["hidden_size"]) // int(text["num_attention_heads"]))
    if dtype_bytes is None:
        dtype_bytes = DTYPE_BYTES.get(str(text.get("torch_dtype") or config.get("torch_dtype") or "bfloat16"), 2)
    return 2 * layers * heads * head_dim * dtype_bytes


def workload_name(path):
    """`weka` of `.../weka-s20-l8192-t64.trace.jsonl`."""
    return os.path.basename(path).split("-")[0].split(".")[0]


def read_rows(path):
    rows = []
    with open(path) as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    rows.sort(key=lambda row: row["timestamp"])
    return rows


def block_of(path):
    sidecar = path[:-len(".jsonl")] + ".json" if path.endswith(".jsonl") else None
    if sidecar and os.path.exists(sidecar):
        with open(sidecar) as handle:
            return int(json.load(handle).get("block", 64))
    return 64


def make_registry():
    registry = promtext.Registry()
    registry.counter("kvobs_offered_requests_total", "Requests the trace has sent so far.", ["workload"])
    registry.counter("kvobs_offered_prompt_tokens_total", "Prompt tokens of the requests sent so far.", ["workload"])
    registry.counter("kvobs_offered_reusable_tokens_total",
                     "Prompt tokens whose leading blocks an earlier request sent.", ["workload", "scope"])
    registry.counter("kvobs_offered_new_tokens_total", "Prompt tokens no earlier request sent as a prefix.",
                     ["workload"])
    registry.gauge("kvobs_sessions_active", "Sessions with a call in the last 60 s of trace time.", ["workload"])
    registry.gauge("kvobs_session_distinct_tokens", "Distinct tokens a session has sent.", ["workload", "stat"])
    registry.gauge("kvobs_kv_bytes_per_token", "Bytes of KV cache one token takes, from the model config.")
    registry.gauge("kvobs_run_info", "1 while a replay runs.", ["workload", "size", "profile", "preset"])
    registry.gauge("kvobs_workload_attribute", "The numeric attributes of the built file (attributes.py).",
                   ["workload", "attribute"])
    return registry


class Offered:
    """Counts what the trace offers, one row at a time, in arrival order."""

    def __init__(self, registry, workload, block):
        self.registry = registry
        self.workload = workload
        self.block = block
        self.reuse = attributes.Reuse()
        self.last_call = {}
        self.blocks = {}
        for scope in ("session", "cross_session"):
            registry.inc("kvobs_offered_reusable_tokens_total", 0, workload=workload, scope=scope)
        registry.inc("kvobs_offered_requests_total", 0, workload=workload)
        registry.inc("kvobs_offered_prompt_tokens_total", 0, workload=workload)
        registry.inc("kvobs_offered_new_tokens_total", 0, workload=workload)
        self.tick(0.0)

    def add(self, row):
        tokens = int(row["input_length"])
        session = row.get("session")
        hit, cross = self.reuse.hit, self.reuse.cross
        self.reuse.add(row["hash_ids"], tokens, self.block, session)
        reused = self.reuse.hit - hit
        crossed = self.reuse.cross - cross
        labels = {"workload": self.workload}
        self.registry.inc("kvobs_offered_requests_total", 1, **labels)
        self.registry.inc("kvobs_offered_prompt_tokens_total", tokens, **labels)
        self.registry.inc("kvobs_offered_reusable_tokens_total", reused - crossed, scope="session", **labels)
        self.registry.inc("kvobs_offered_reusable_tokens_total", crossed, scope="cross_session", **labels)
        self.registry.inc("kvobs_offered_new_tokens_total", tokens - reused, **labels)
        key = session if session is not None else -1
        self.last_call[key] = float(row["timestamp"])
        self.blocks.setdefault(key, set()).update(row["hash_ids"])

    def tick(self, trace_now):
        """Refresh the gauges at trace time `trace_now`."""
        active = sum(1 for at in self.last_call.values() if at >= trace_now - ACTIVE_WINDOW_S)
        self.registry.set("kvobs_sessions_active", active, workload=self.workload)
        sizes = sorted(len(keys) * self.block for keys in self.blocks.values())
        p50 = attributes.percentile(sizes, 0.5) if sizes else 0
        self.registry.set("kvobs_session_distinct_tokens", p50, workload=self.workload, stat="p50")
        self.registry.set("kvobs_session_distinct_tokens", sizes[-1] if sizes else 0, workload=self.workload,
                          stat="max")


def publish_attributes(registry, workload, path):
    try:
        row = attributes.of_built(path, "unused")
    except Exception as error:  # noqa: BLE001, a table that fails must not stop the run
        print("workload_exporter: no attributes: %s" % error, file=sys.stderr)
        return
    for name, value in row.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            registry.set("kvobs_workload_attribute", value, workload=workload, attribute=name)


def run(rows, offered, sec_mult, clock=time.monotonic, sleep=time.sleep, stop=lambda: False):
    """Send every row to `offered` at its trace time; returns when the trace is done."""
    start = clock()
    for row in rows:
        due = float(row["timestamp"]) * sec_mult
        while True:
            elapsed = clock() - start
            offered.tick(elapsed / sec_mult if sec_mult else elapsed)
            if elapsed >= due or stop():
                break
            sleep(min(1.0, due - elapsed))
        if stop():
            return
        offered.add(row)
    offered.tick((clock() - start) / sec_mult if sec_mult else 0.0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("file", help="a built .trace.jsonl")
    parser.add_argument("--sec-mult", type=float, default=float(os.environ.get("SEC_MULT", "1") or 1))
    parser.add_argument("--port", type=int, default=9105)
    parser.add_argument("--size", default=os.environ.get("SIZE", ""))
    parser.add_argument("--profile", default=os.environ.get("PROFILE", ""))
    parser.add_argument("--preset", default=os.environ.get("PRESET", ""))
    parser.add_argument("--model-config", help="a config.json to take the KV bytes a token from")
    parser.add_argument("--kv-bytes-per-token", type=int, default=int(os.environ.get("KV_BYTES_PER_TOKEN") or 0))
    parser.add_argument("--linger", type=float, default=-1.0,
                        help="seconds to keep serving after the trace ends; until stopped by default")
    args = parser.parse_args(argv)

    registry = make_registry()
    workload = workload_name(args.file)
    if args.model_config:
        with open(args.model_config) as handle:
            registry.set("kvobs_kv_bytes_per_token", kv_bytes_per_token(json.load(handle)))
    elif args.kv_bytes_per_token:
        registry.set("kvobs_kv_bytes_per_token", args.kv_bytes_per_token)
    registry.set("kvobs_run_info", 1, workload=workload, size=args.size, profile=args.profile, preset=args.preset)
    publish_attributes(registry, workload, args.file)
    offered = Offered(registry, workload, block_of(args.file))
    server = promtext.serve(registry, args.port)

    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    signal.signal(signal.SIGINT, lambda *_: stopping.append(1))
    run(read_rows(args.file), offered, args.sec_mult, stop=lambda: bool(stopping))
    deadline = time.monotonic() + args.linger if args.linger >= 0 else float("inf")
    while not stopping and time.monotonic() < deadline:
        time.sleep(0.5)
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
