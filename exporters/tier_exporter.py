"""Size and file count of the fs tier directory, as Prometheus series.

    python exporters/tier_exporter.py --dir /kvcache --port 9106

Every `--every` seconds it walks the directory with os.scandir and publishes

    kvobs_tier_bytes{tier}           bytes the tier's files take
    kvobs_tier_files{tier}           how many files it holds
    kvobs_tier_walk_seconds{tier}    how long the walk took
    kvobs_tier_walk_truncated{tier}  1 when the walk hit its time cap and the numbers are a floor
    kvobs_kv_bytes_per_token         from KV_BYTES_PER_TOKEN, when set: the rules need it while
                                     no replay runs

The tier label is vLLM's own name for the fs tier, `1:fs`, so the panels can join on it.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import promtext  # noqa: E402


def walk(root, cap_s=3.0, clock=time.monotonic):
    """`(bytes, files, truncated)` under `root`, giving up after `cap_s` seconds."""
    start = clock()
    total = 0
    files = 0
    stack = [root]
    while stack:
        if clock() - start > cap_s:
            return total, files, True
        path = stack.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, False


def make_registry():
    registry = promtext.Registry()
    registry.gauge("kvobs_tier_bytes", "Bytes the tier's files take.", ["tier"])
    registry.gauge("kvobs_tier_files", "Files the tier holds.", ["tier"])
    registry.gauge("kvobs_tier_walk_seconds", "Seconds the last walk of the tier took.", ["tier"])
    registry.gauge("kvobs_tier_walk_truncated", "1 when the walk hit its time cap.", ["tier"])
    registry.gauge("kvobs_kv_bytes_per_token", "Bytes of KV cache one token takes, from the model config.")
    return registry


def update(registry, root, tier, cap_s):
    start = time.monotonic()
    total, files, truncated = walk(root, cap_s)
    registry.set("kvobs_tier_bytes", total, tier=tier)
    registry.set("kvobs_tier_files", files, tier=tier)
    registry.set("kvobs_tier_walk_seconds", round(time.monotonic() - start, 3), tier=tier)
    registry.set("kvobs_tier_walk_truncated", 1 if truncated else 0, tier=tier)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=os.environ.get("DISK_DIR", "/kvcache"))
    parser.add_argument("--tier", default="1:fs")
    parser.add_argument("--port", type=int, default=9106)
    parser.add_argument("--every", type=float, default=5.0)
    parser.add_argument("--cap", type=float, default=3.0, help="seconds a walk may take")
    args = parser.parse_args(argv)
    registry = make_registry()
    bytes_per_token = os.environ.get("KV_BYTES_PER_TOKEN")
    if bytes_per_token:
        registry.set("kvobs_kv_bytes_per_token", int(bytes_per_token))
    promtext.serve(registry, args.port)
    while True:
        update(registry, args.dir, args.tier, args.cap)
        time.sleep(args.every)


if __name__ == "__main__":
    sys.exit(main())
