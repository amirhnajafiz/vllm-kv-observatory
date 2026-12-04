"""Per request rows of a finished replay, for dashboard 4's Infinity panels.

    python workloads/results.py <built .trace.jsonl> <result dir> [--sec-mult 1]

Reads the client's detailed result (`vllm bench serve --save-detailed`, the newest .json in
the result dir) and joins it with the trace, row by row: the client sends the trace in file
order and reports its per request lists in the same order (docs/verify.md: verify on
the pinned image). Writes `<result dir>/requests.json` and copies it to
`results/latest.requests.json`, a list of

    {"i", "arrival_s", "session", "turn", "input_length", "output_length", "ttft_s", "ok"}
"""

import argparse
import glob
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(os.path.dirname(HERE), "results")


def join(rows, detail, sec_mult=1.0):
    ttfts = detail.get("ttfts") or []
    errors = detail.get("errors") or []
    found = []
    for index, row in enumerate(rows):
        ttft = ttfts[index] if index < len(ttfts) else None
        error = errors[index] if index < len(errors) else ""
        found.append({"i": index, "arrival_s": round(float(row["timestamp"]) * sec_mult, 3),
                      "session": row.get("session"), "turn": row.get("turn"),
                      "input_length": row["input_length"], "output_length": row["output_length"],
                      "ttft_s": round(ttft, 4) if isinstance(ttft, (int, float)) and ttft > 0 else None,
                      "ok": not error and isinstance(ttft, (int, float)) and ttft > 0})
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("trace")
    parser.add_argument("result_dir")
    parser.add_argument("--sec-mult", type=float, default=1.0)
    args = parser.parse_args(argv)
    candidates = [path for path in glob.glob(os.path.join(args.result_dir, "*.json"))
                  if not path.endswith("requests.json")]
    if not candidates:
        raise SystemExit("results.py: no result file in %s" % args.result_dir)
    with open(max(candidates, key=os.path.getmtime)) as handle:
        detail = json.load(handle)
    with open(args.trace) as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    found = join(rows, detail, args.sec_mult)
    out = os.path.join(args.result_dir, "requests.json")
    with open(out, "w") as handle:
        json.dump(found, handle)
    os.makedirs(RESULTS, exist_ok=True)
    shutil.copyfile(out, os.path.join(RESULTS, "latest.requests.json"))
    failed = sum(1 for row in found if not row["ok"])
    print("results.py: %d requests, %d without a first token, %s" % (len(found), failed, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
