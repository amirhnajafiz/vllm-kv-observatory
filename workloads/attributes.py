"""The attributes of a workload as the bench client sends it, one table row each.

    python workloads/attributes.py built/d04-s200.jsonl built/d17-s16-l40960.trace.jsonl
    python workloads/attributes.py --raw d16 d17         a whole Claude Code corpus, uncut
    python workloads/attributes.py --json ...            the same as JSON lines

Prefix reuse is the share of input tokens a prefix cache without a limit
would serve: a request's leading blocks already sent by an earlier request,
in arrival order. Cross session is the part of it first sent by another
session, a shared system or tool prompt. A trace's blocks are its hash ids;
a text row is tokenized and cut into 16 token blocks.

The turn columns compare each call with its session's call before it: the
share of its tokens that repeat that call's prefix, the tokens past it, how
far in a call departs when it does not keep the whole last call, the share
of calls shorter than the last, and the distinct tokens a session sends.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build  # noqa: E402

TEXT_BLOCK = 16
COLUMNS = ["dataset", "rows", "sessions", "calls_per_session", "input_mean", "input_p50", "input_p99", "input_max",
           "output_mean", "output_p50", "output_max", "prefix_reuse", "cross_session", "distinct_tokens",
           "duration_s", "rate_per_s", "sub_agent_calls", "last_turn_p50", "last_turn_mean",
           "new_per_turn_p50", "departs_at_p50", "shrink_share", "session_tokens_p50"]


def percentile(values, share):
    ordered = sorted(values)
    if not ordered:
        return 0
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


class Reuse:
    """Counts the leading blocks of each request that an earlier one sent."""

    def __init__(self):
        self.first = {}
        self.hit = 0
        self.cross = 0
        self.total = 0

    def add(self, blocks, tokens, block, session):
        run = 0
        cross = 0
        for key in blocks:
            if key not in self.first:
                break
            run += 1
            if session is not None and self.first[key] != session:
                cross += 1
        self.hit += min(run * block, tokens)
        self.cross += min(cross * block, tokens)
        self.total += tokens
        for key in blocks:
            self.first.setdefault(key, session)


def common_prefix(first, second):
    """How many leading blocks two calls share."""
    count = 0
    for one, other in zip(first, second):
        if one != other:
            break
        count += 1
    return count


class Turns:
    """Each call against the call its session sent before it."""

    def __init__(self):
        self.last = {}
        self.blocks = {}
        self.shared = []
        self.new = []
        self.departs = []
        self.shrunk = 0

    def add(self, blocks, tokens, block, session):
        if session is None:
            return
        self.blocks.setdefault(session, set()).update(blocks)
        if session in self.last:
            before, before_tokens = self.last[session]
            run = common_prefix(before, blocks)
            shared = min(run * block, tokens)
            self.shared.append(shared / float(max(1, tokens)))
            self.new.append(tokens - shared)
            if run < len(before) and run < len(blocks):
                self.departs.append(run * block)
            if tokens < before_tokens:
                self.shrunk += 1
        self.last[session] = (list(blocks), tokens)

    def row(self, block):
        if not self.shared:
            return {"last_turn_p50": "", "last_turn_mean": "", "new_per_turn_p50": "", "departs_at_p50": "",
                    "shrink_share": "", "session_tokens_p50": ""}
        sizes = [len(keys) * block for keys in self.blocks.values()]
        return {"last_turn_p50": round(percentile(self.shared, 0.5), 3),
                "last_turn_mean": round(sum(self.shared) / len(self.shared), 3),
                "new_per_turn_p50": percentile(self.new, 0.5),
                "departs_at_p50": percentile(self.departs, 0.5) if self.departs else "",
                "shrink_share": round(self.shrunk / float(len(self.shared)), 3),
                "session_tokens_p50": percentile(sizes, 0.5)}


def text_blocks(tokenizer, prompt):
    """The chained keys of a prompt's full 16 token blocks."""
    ids = tokenizer.encode(prompt, add_special_tokens=False).ids
    keys = []
    last = None
    for start in range(0, len(ids) - TEXT_BLOCK + 1, TEXT_BLOCK):
        last = hash((last, tuple(ids[start:start + TEXT_BLOCK])))
        keys.append(last)
    return keys, len(ids)


class Tally:
    """The running counts of one workload."""

    def __init__(self, name):
        self.name = name
        self.inputs = []
        self.outputs = []
        self.sessions = set()
        self.reuse = Reuse()
        self.turns = Turns()
        self.block = None
        self.distinct = 0
        self.last_at = None
        self.sub = 0

    def add(self, tokens, output, blocks, block, session=None, at=None, sub=False):
        self.inputs.append(tokens)
        self.outputs.append(output)
        if session is not None:
            self.sessions.add(session)
        before = len(self.reuse.first)
        self.reuse.add(blocks, tokens, block, session)
        self.turns.add(blocks, tokens, block, session)
        self.block = block
        self.distinct += (len(self.reuse.first) - before) * block
        if at is not None:
            self.last_at = at if self.last_at is None else max(self.last_at, at)
        self.sub += 1 if sub else 0

    def row(self):
        rows = len(self.inputs)
        sessions = len(self.sessions)
        found = {"dataset": self.name, "rows": rows, "sessions": sessions or "",
                 "calls_per_session": round(rows / float(sessions), 1) if sessions else "",
                 "input_mean": sum(self.inputs) // max(1, rows), "input_p50": percentile(self.inputs, 0.5),
                 "input_p99": percentile(self.inputs, 0.99), "input_max": max(self.inputs or [0]),
                 "output_mean": sum(self.outputs) // max(1, rows), "output_p50": percentile(self.outputs, 0.5),
                 "output_max": max(self.outputs or [0]),
                 "prefix_reuse": round(self.reuse.hit / float(max(1, self.reuse.total)), 3),
                 "cross_session": round(self.reuse.cross / float(max(1, self.reuse.total)), 3),
                 "distinct_tokens": self.distinct, "duration_s": "", "rate_per_s": "", "sub_agent_calls": ""}
        if self.last_at:
            found["duration_s"] = round(self.last_at, 1)
            found["rate_per_s"] = round(rows / self.last_at, 2)
        if self.sub:
            found["sub_agent_calls"] = round(self.sub / float(rows), 3)
        found.update(self.turns.row(self.block or build.BLOCK))
        return found


def of_built(path, tokenizer_name):
    """The attributes of a file build.py wrote."""
    name = os.path.basename(path).split(".")[0]
    sidecar = path[:-len(".jsonl")] + ".json"
    block = build.BLOCK
    if os.path.exists(sidecar):
        with open(sidecar) as handle:
            block = json.load(handle).get("block", build.BLOCK)
    tally = Tally(name)
    tokenizer = None
    with open(path) as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if "hash_ids" in row:
                tally.add(row["input_length"], row["output_length"], row["hash_ids"], block,
                          row.get("session"), row.get("timestamp"), row.get("sub", False))
                continue
            if tokenizer is None:
                tokenizer = build.load_tokenizer(tokenizer_name)
            keys, tokens = text_blocks(tokenizer, row["prompt"])
            tally.add(tokens, row["output_tokens"], keys, TEXT_BLOCK, row.get("session"))
    return tally.row()


def of_raw(dataset, raw):
    """The attributes of a whole Claude Code corpus, no call cut. Each
    session's ids are its own unless the corpus says they are global, so a
    local corpus is counted a session at a time."""
    spec = build.SPECS[dataset]
    if spec["kind"] != "cc":
        raise SystemExit("--raw reads the Claude Code corpora: %s" % ", ".join(
            name for name, found in sorted(build.SPECS.items()) if found["kind"] == "cc"))
    tally = Tally("%s raw" % dataset)
    path = os.path.join(raw, spec["source"], spec["file"])
    span = 0.0
    for number, (_, line) in enumerate(build.cc_lines(path)):
        session = build.cc_session(line)
        block = int(session.get("block_size") or build.BLOCK)
        if session.get("hash_id_scope") != "global":
            tally.reuse.first = {}
        calls = build.cc_calls(session)
        for at, tokens, output, ids, sub in calls:
            tally.add(tokens, output, ids, block, number, None, sub)
        if calls:
            span += calls[-1][0] - calls[0][0]
    found = tally.row()
    found["distinct_tokens"] = ""
    found["duration_s"] = round(span / max(1, len(tally.sessions)), 1)
    found["rate_per_s"] = ""
    return found


def main(argv=None):
    """Entry point of attributes.py."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="+", help="built files, or dataset ids with --raw")
    parser.add_argument("--raw", action="store_true", help="read the raw corpora of these dataset ids")
    parser.add_argument("--raw-dir", default=build.RAW)
    parser.add_argument("--tokenizer", default="Qwen/Qwen3-4B-Instruct-2507")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    rows = [of_raw(name, args.raw_dir) if args.raw else of_built(name, args.tokenizer) for name in args.paths]
    if args.json:
        for row in rows:
            print(json.dumps(row))
        return 0
    print("| " + " | ".join(COLUMNS) + " |")
    print("| " + " | ".join("---" for _ in COLUMNS) + " |")
    for row in rows:
        print("| " + " | ".join(str(row[column]) for column in COLUMNS) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
