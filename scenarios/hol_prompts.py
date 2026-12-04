"""Distinct long prompts sent a few at a time, watching the engine for a stall (scenario hol_wedge).

    python scenarios/hol_prompts.py --url http://127.0.0.1:8000 --model M --prompts 24 \
        --tokens 5600 --concurrency 4 --idle 120

Each prompt is a fixed list of token ids from a seeded generator, so a second pass (and a pass
after an engine restart with PYTHONHASHSEED=0) asks for exactly the same blocks again. While
the requests run it reads /metrics every second. If requests wait, none runs and no token is
produced for --idle seconds, it reports a wedge and exits 3; when every request finishes it
exits 0; a request error exits 1.
"""

import argparse
import json
import random
import re
import sys
import threading
import time
import urllib.request

METRIC = re.compile(r"^(vllm:[a-z_]+)(\{[^}]*\})?\s+([0-9.eE+-]+|NaN)$")


def prompts(count, tokens, seed=0, low=1000, high=30000):
    rng = random.Random(seed)
    return [[rng.randrange(low, high) for _ in range(tokens)] for _ in range(count)]


def scrape(url):
    totals = {}
    with urllib.request.urlopen(url + "/metrics", timeout=5) as response:
        for line in response.read().decode().splitlines():
            match = METRIC.match(line)
            if match and match.group(3) != "NaN":
                totals[match.group(1)] = totals.get(match.group(1), 0.0) + float(match.group(3))
    return totals


def send(url, model, prompt, max_tokens, results, index):
    body = json.dumps({"model": model, "prompt": prompt, "max_tokens": max_tokens, "temperature": 0,
                       "ignore_eos": True}).encode()
    request = urllib.request.Request(url + "/v1/completions", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=3600) as response:
            json.load(response)
        results[index] = "ok"
    except Exception as error:  # noqa: BLE001
        results[index] = "error: %s" % error


def stalled(sample, before):
    """Requests wait, none runs, and no token moved since `before`."""
    return (sample.get("vllm:num_requests_waiting", 0) > 0 and sample.get("vllm:num_requests_running", 0) == 0
            and sample.get("vllm:generation_tokens_total", 0) == before.get("vllm:generation_tokens_total", 0)
            and sample.get("vllm:prompt_tokens_total", 0) == before.get("vllm:prompt_tokens_total", 0))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--model", required=True)
    parser.add_argument("--prompts", type=int, default=24)
    parser.add_argument("--tokens", type=int, default=5600)
    parser.add_argument("--max-tokens", type=int, default=16)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--idle", type=float, default=120.0, help="seconds of stall that count as a wedge")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    batch = prompts(args.prompts, args.tokens, args.seed)
    results = [None] * len(batch)
    gate = threading.Semaphore(args.concurrency)

    def worker(index):
        with gate:
            send(args.url, args.model, batch[index], args.max_tokens, results, index)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(len(batch))]
    for thread in threads:
        thread.start()
    since = None
    before = {}
    while any(result is None for result in results):
        time.sleep(1)
        try:
            sample = scrape(args.url)
        except OSError:
            continue
        if stalled(sample, before):
            since = since or time.monotonic()
            if time.monotonic() - since >= args.idle:
                done = sum(1 for result in results if result is not None)
                print("WEDGED: %d of %d done, %d waiting, 0 running, no token for %ds"
                      % (done, len(batch), sample.get("vllm:num_requests_waiting", 0), args.idle))
                return 3
        else:
            since = None
            before = sample
    errors = [result for result in results if result != "ok"]
    print("finished: %d requests, %d errors%s" % (len(results), len(errors), (": " + errors[0]) if errors else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
