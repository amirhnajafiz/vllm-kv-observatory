"""Builds a fetched public workload into a file `vllm bench serve` reads.

    python workloads/build.py list
    python workloads/build.py d04 --sessions 55        ShareGPT, 8 turns, 2048 token system prompt
    python workloads/build.py d12 --requests 992       sonnet, 550 token inputs
    python workloads/build.py d07 --window 1200        Mooncake conversation, 20 minutes
    python workloads/build.py d11 --sessions 12        agent traces, BrowseComp+
    python workloads/build.py d17 --sessions 16 --max-len 40960   Weka Claude Code, cut to the context
    python workloads/build.py d18 --sessions 20 --max-len 40960   Exgentic v2 SWE-bench, cut as d17
    python workloads/build.py weka --sessions 20 --max-len 8192 --serial   one session after another

The three agent workloads of this repository have names of their own: weka (d17), swe
(d16) and exg (d18); a built file takes the name it was asked by.

A text corpus becomes a `custom` JSONL, one request a row with `prompt` and
`output_tokens`; a conversation's rows carry the system prompt and the
transcript so far, in round robin over the sessions, so a turn follows its
session's last one. A source with lengths and no text becomes a
`timed_trace` JSONL, whose `hash_ids` say what two prompts share. Beside
each file a `.json` holds the counts and the bench flags.
"""

import argparse
import datetime
import glob
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
BUILT = os.path.join(HERE, "built")
BLOCK = 512
MESSAGE_CAP = 512

SPECS = {
    "d02": dict(kind="chat", source="sharegpt", turns=2, system=0, max_len=4096),
    "d03": dict(kind="chat", source="lmsys-chat-1m", turns=8, system=512, max_len=16384),
    "d04": dict(kind="chat", source="sharegpt", turns=8, system=2048, max_len=16384),
    "d05": dict(kind="chat", source="sharegpt", turns=8, system=0, max_len=16384),
    "d07": dict(kind="mooncake", source="mooncake-conversation", max_len=32768),
    "d08": dict(kind="chat", source="sharegpt", turns=1, system=2048, max_len=4096),
    "d11": dict(kind="agent", source="agent-traces", field="benchmark", match="browsecomp", max_len=131072),
    "d12": dict(kind="sonnet", source="sonnet", input=550, output=150, max_len=2048),
    "d13": dict(kind="agent", source="agent-traces", field="harness", match="smolagents", max_len=65536),
    "d16": dict(kind="cc", source="swebench-cc-traces", file="train.jsonl", max_len=131072),
    "d17": dict(kind="cc", source="weka-cc-traces", file="traces.jsonl", max_len=131072),
    "d18": dict(kind="agent", source="agent-traces-v2", field="benchmark", match="swebench", max_len=131072,
                block=64, cut=True),
}


def load_tokenizer(name):
    """A fast tokenizer by hub id or `tokenizer.json` path."""
    try:
        from tokenizers import Tokenizer
    except ImportError:
        raise SystemExit("build.py needs the tokenizers package: pip install tokenizers")
    if os.path.exists(name):
        return Tokenizer.from_file(name)
    return Tokenizer.from_pretrained(name)


def count(tokenizer, text):
    return len(tokenizer.encode(text, add_special_tokens=False).ids)


def clip(tokenizer, text, cap):
    """The text cut to its first `cap` tokens."""
    ids = tokenizer.encode(text, add_special_tokens=False).ids
    if len(ids) <= cap:
        return text
    return tokenizer.decode(ids[:cap])


def system_text(tokenizer, tokens):
    """A system prompt of `tokens` tokens, the same text every time."""
    if tokens <= 0:
        return ""
    lines = []
    text = ""
    while count(tokenizer, text) < tokens:
        number = len(lines) + 1
        lines.append("Rule %d: keep answer %d consistent with the conversation so far and state every assumption."
                     % (number, number))
        text = "You are a careful assistant.\n" + "\n".join(lines)
    return clip(tokenizer, text, tokens) + "\n\n"


def read_sharegpt(raw_dir):
    """Every conversation as a list of (role, text)."""
    path = os.path.join(raw_dir, "ShareGPT_V3_unfiltered_cleaned_split.json")
    with open(path) as handle:
        data = json.load(handle)
    roles = {"human": "user", "gpt": "assistant"}
    found = []
    for entry in data:
        messages = entry.get("conversations") or []
        found.append([(roles.get(m.get("from"), ""), m.get("value") or "") for m in messages])
    return found


def read_lmsys(raw_dir):
    import pyarrow.parquet as pq
    found = []
    for path in sorted(glob.glob(os.path.join(raw_dir, "**", "*.parquet"), recursive=True)):
        table = pq.read_table(path, columns=["conversation"])
        for messages in table["conversation"].to_pylist():
            found.append([(m.get("role") or "", m.get("content") or "") for m in messages or []])
    return found


def pairs(conversation):
    """The (user, assistant) turns of one conversation, in order."""
    found = []
    for index in range(len(conversation) - 1):
        role, text = conversation[index]
        next_role, reply = conversation[index + 1]
        if role == "user" and next_role == "assistant" and text and reply:
            found.append((text, reply))
    return found


def build_chat(spec, args, tokenizer):
    """`sessions` conversations of exactly `turns` turns, each message cut
    to MESSAGE_CAP tokens, one system prompt shared by every session."""
    raw_dir = os.path.join(args.raw, spec["source"])
    conversations = read_lmsys(raw_dir) if spec["source"] == "lmsys-chat-1m" else read_sharegpt(raw_dir)
    random.Random(args.seed).shuffle(conversations)
    system = system_text(tokenizer, spec["system"])
    sessions = []
    for conversation in conversations:
        turns = pairs(conversation)
        if len(turns) < spec["turns"]:
            continue
        cut = []
        for user, reply in turns[:spec["turns"]]:
            cut.append((clip(tokenizer, user, MESSAGE_CAP), clip(tokenizer, reply, MESSAGE_CAP)))
        sessions.append(cut)
        if len(sessions) >= args.sessions:
            break
    if len(sessions) < args.sessions:
        raise SystemExit("%d conversations of %d turns, %d asked" % (len(sessions), spec["turns"], args.sessions))
    rows = []
    transcripts = [system for _ in sessions]
    distinct = count(tokenizer, system) if system else 0
    for turn in range(spec["turns"]):
        for session, cut in enumerate(sessions):
            user, reply = cut[turn]
            prompt = transcripts[session] + "User: " + user + "\n"
            output = max(1, count(tokenizer, reply))
            rows.append({"prompt": prompt, "output_tokens": output, "input_tokens": count(tokenizer, prompt),
                         "session": session, "turn": turn})
            transcripts[session] = prompt + "Assistant: " + reply + "\n"
    for transcript in transcripts:
        distinct += count(tokenizer, transcript) - (count(tokenizer, system) if system else 0)
    return rows, {"sessions": len(sessions), "distinct_tokens": distinct,
                  "context_per_session": distinct // max(1, len(sessions))}


def build_sonnet(spec, args, tokenizer):
    """Random lines of the sonnets up to the input length, as the client's
    old sonnet dataset built them: almost nothing shared."""
    with open(os.path.join(args.raw, spec["source"], "sonnet.txt")) as handle:
        lines = [line.strip() for line in handle if line.strip()]
    head = "Pick as many lines as you can from these poem lines:\n"
    per_line = sum(count(tokenizer, line + "\n") for line in lines) / float(len(lines))
    take = max(1, int(round((spec["input"] - count(tokenizer, head)) / per_line)))
    rng = random.Random(args.seed)
    rows = []
    for _ in range(args.requests):
        prompt = head + "\n".join(rng.choices(lines, k=take))
        rows.append({"prompt": prompt, "output_tokens": spec["output"], "input_tokens": count(tokenizer, prompt)})
    return rows, {"distinct_tokens": sum(row["input_tokens"] for row in rows)}


def cover(ids, tokens, fresh, block=BLOCK):
    """The ids that cover `tokens` tokens: cut, or padded with new ones."""
    need = max(1, -(-int(tokens) // block))
    ids = list(ids[:need])
    while len(ids) < need:
        fresh[0] += 1
        ids.append(fresh[0])
    return ids


def build_mooncake(spec, args, tokenizer):
    """The first `window` seconds of the trace, requests over the context
    dropped, timestamps in seconds from the first kept one. The release
    stamps requests in bins of a few seconds, spread here inside each bin."""
    path = os.path.join(args.raw, spec["source"], "conversation_trace.jsonl")
    fresh = [1 << 62]
    rng = random.Random(args.seed)
    entries = []
    with open(path) as handle:
        for line in handle:
            if line.strip():
                entries.append(json.loads(line))
    stamps = sorted({entry["timestamp"] for entry in entries})
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    bin_s = min(gaps) / 1000.0 if gaps else 0.0
    rows = []
    dropped = 0
    for entry in entries:
        at = entry["timestamp"] / 1000.0
        if at >= args.window:
            continue
        output = max(1, int(entry["output_length"]))
        if entry["input_length"] + output > spec["max_len"]:
            dropped += 1
            continue
        rows.append({"timestamp": round(at + rng.uniform(0.0, bin_s), 6), "input_length": int(entry["input_length"]),
                     "output_length": output, "hash_ids": cover(entry["hash_ids"], entry["input_length"], fresh)})
    rows.sort(key=lambda row: row["timestamp"])
    return rows, {"dropped_over_context": dropped, "window_s": args.window}


def agent_sessions(raw_dir):
    """`(harness, benchmark, [(start_s, input_tokens, output_tokens)])` per session."""
    import pyarrow.parquet as pq
    for path in sorted(glob.glob(os.path.join(raw_dir, "**", "*.parquet"), recursive=True)):
        table = pq.read_table(path, columns=["harness", "benchmark", "spans"])
        columns = zip(table["harness"].to_pylist(), table["benchmark"].to_pylist(), table["spans"].to_pylist())
        for harness, benchmark, spans in columns:
            calls = []
            for span in spans:
                attributes = span.get("attributes") or {}
                if attributes.get("gen_ai.operation.name") != "chat":
                    continue
                try:
                    start = datetime.datetime.fromisoformat(span["start_time"]).timestamp()
                    calls.append((start, int(attributes["gen_ai.usage.input_tokens"]),
                                  int(attributes["gen_ai.usage.output_tokens"])))
                except (KeyError, ValueError, TypeError):
                    continue
            calls.sort()
            yield harness or "", benchmark or "", [call for call in calls if call[1] > 0]


def plain(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def build_agent(spec, args, tokenizer):
    """`sessions` agent sessions with their real token counts and the
    seconds between their calls, every session starting at 0. The source
    has no text, so the ids follow the input's growth: a call at least as
    long as the last keeps the last prompt as its prefix, a shorter one (a
    compaction) keeps the head alone. The head is the shortest first call,
    standing for the system and tool prompt every session shares. A spec
    with `cut` is cut as a Claude Code trace is: turns, pauses, outputs and
    the context, a call past it clipped rather than ending its session."""
    cut = spec.get("cut", False)
    block = spec.get("block", BLOCK)
    max_len = (args.max_len or spec["max_len"]) if cut else spec["max_len"]
    seen = set()
    sessions = []
    for harness, benchmark, calls in agent_sessions(os.path.join(args.raw, spec["source"])):
        seen.add("%s/%s" % (harness, benchmark))
        value = harness if spec["field"] == "harness" else benchmark
        if calls and spec["match"] in plain(value):
            sessions.append(calls)
    if len(sessions) < args.sessions:
        raise SystemExit("%d sessions with %s like %s, %d asked; the source has %s"
                         % (len(sessions), spec["field"], spec["match"], args.sessions, ", ".join(sorted(seen))))
    random.Random(args.seed).shuffle(sessions)
    sessions = sessions[:args.sessions]
    fresh = [1 << 62]
    head = cover([], min(calls[0][1] for calls in sessions), fresh, block)
    rows = []
    clipped = 0
    for session, calls in enumerate(sessions):
        last = []
        last_tokens = 0
        if cut:
            calls = calls[:args.turns or None]
        at = 0.0
        for turn, (start, tokens, output) in enumerate(calls):
            output = max(1, output)
            gap = start - calls[turn - 1][0] if turn else 0.0
            at = at + min(max(0.0, gap), args.max_gap) if cut else start - calls[0][0]
            if cut:
                output = min(output, args.max_out)
            if tokens + output > max_len:
                if not cut:
                    break
                tokens = max_len - output
                clipped += 1
            base = last if last and tokens >= last_tokens else head
            ids = cover(base, tokens, fresh, block)
            rows.append({"timestamp": round(at, 6), "input_length": tokens, "output_length": output,
                         "hash_ids": ids, "session": session, "turn": turn})
            last, last_tokens = ids, tokens
    rows.sort(key=lambda row: row["timestamp"])
    extra = {"sessions": len(sessions)}
    if cut:
        extra.update(block=block, max_len=max_len, clipped_to_context=clipped, max_gap_s=args.max_gap,
                     max_out=args.max_out, turns_cap=args.turns)
    return rows, extra


def cc_session(line):
    """One session line of a Claude Code trace. The SWE-bench release
    writes its list fields as Python literals inside strings."""
    import ast
    session = json.loads(line)
    for key in ("requests", "models"):
        if isinstance(session.get(key), str):
            session[key] = ast.literal_eval(session[key])
    for key in ("block_size",):
        if isinstance(session.get(key), str):
            session[key] = int(session[key])
    return session


def cc_calls(session):
    """Every model call of a session, the main agent's and its sub agents',
    in time order, as `(t, input, output, hash_ids, sub)`."""
    calls = []
    for request in session.get("requests") or []:
        if request.get("type") == "subagent":
            for inner in request.get("requests") or []:
                if "in" in inner:
                    calls.append((float(inner["t"]), int(inner["in"]), int(inner["out"]), inner["hash_ids"], True))
        elif "in" in request:
            calls.append((float(request["t"]), int(request["in"]), int(request["out"]), request["hash_ids"], False))
    calls.sort(key=lambda call: call[0])
    return calls


def cc_lines(path, picks=None):
    """The session lines of the file, or only those at the indexes in `picks`."""
    with open(path) as handle:
        for index, line in enumerate(handle):
            if line.strip() and (picks is None or index in picks):
                yield index, line


def build_cc(spec, args, tokenizer):
    """`sessions` Claude Code sessions picked at random, each call at its
    recorded time with every pause cut to `max_gap` seconds, at most
    `turns` calls a session, every session starting at 0. A call longer
    than the context keeps its first blocks, so it still shares its prefix;
    outputs are cut to `max_out`. Ids local to a session are moved apart
    so two sessions never share a block by accident."""
    path = os.path.join(args.raw, spec["source"], spec["file"])
    count_lines = sum(1 for _ in cc_lines(path))
    if count_lines < args.sessions:
        raise SystemExit("%d sessions in %s, %d asked" % (count_lines, path, args.sessions))
    picks = set(random.Random(args.seed).sample(range(count_lines), args.sessions))
    max_len = args.max_len or spec["max_len"]
    fresh = [1 << 62]
    rows = []
    clipped = 0
    block = BLOCK
    for number, (_, line) in enumerate(cc_lines(path, picks)):
        session = cc_session(line)
        block = int(session.get("block_size") or BLOCK)
        offset = 0 if session.get("hash_id_scope") == "global" else (number + 1) << 40
        calls = cc_calls(session)[:args.turns or None]
        at = 0.0
        for turn, (t, tokens, output, ids, sub) in enumerate(calls):
            if turn:
                at += min(max(0.0, t - calls[turn - 1][0]), args.max_gap)
            output = max(1, min(output, args.max_out))
            if tokens + output > max_len:
                tokens = max_len - output
                clipped += 1
            rows.append({"timestamp": round(at, 6), "input_length": tokens, "output_length": output,
                         "hash_ids": cover([offset + i for i in ids], tokens, fresh, block),
                         "session": number, "turn": turn, "sub": sub})
    rows.sort(key=lambda row: row["timestamp"])
    return rows, {"sessions": args.sessions, "block": block, "clipped_to_context": clipped,
                  "max_gap_s": args.max_gap, "max_out": args.max_out, "turns_cap": args.turns}


ALIASES = {"weka": "d17", "swe": "d16", "exg": "d18"}


def serialize(rows, gap):
    """The same calls with each session's calls after the last session's: session k starts
    `gap` seconds after the last call of session k-1, its own pauses kept."""
    order = []
    by_session = {}
    for row in sorted(rows, key=lambda row: row["timestamp"]):
        session = row.get("session")
        if session not in by_session:
            order.append(session)
            by_session[session] = []
        by_session[session].append(row)
    found = []
    start = 0.0
    for session in order:
        calls = by_session[session]
        first = calls[0]["timestamp"]
        for row in calls:
            found.append(dict(row, timestamp=round(start + row["timestamp"] - first, 6)))
        start = found[-1]["timestamp"] + gap
    return found


BUILDERS = {"chat": build_chat, "sonnet": build_sonnet, "mooncake": build_mooncake, "agent": build_agent,
            "cc": build_cc}


def summary_of(name, spec, rows, extra, path):
    """The counts of a built file and the flags that send it."""
    trace = "hash_ids" in rows[0]
    inputs = [row["input_length"] if trace else row["input_tokens"] for row in rows]
    outputs = [row["output_length"] if trace else row["output_tokens"] for row in rows]
    found = {"dataset": name, "source": spec["source"], "rows": len(rows), "max_len": extra.pop("max_len", spec["max_len"]),
             "input_tokens_mean": sum(inputs) // len(inputs), "input_tokens_max": max(inputs),
             "output_tokens_mean": sum(outputs) // len(outputs)}
    if trace:
        block = extra.get("block", BLOCK)
        distinct = set()
        for row in rows:
            distinct.update(row["hash_ids"])
        found["distinct_tokens"] = len(distinct) * block
        found["duration_s"] = rows[-1]["timestamp"]
        found["bench_flags"] = ("--dataset-name timed_trace --dataset-path %s --timed-trace-chunk-hash-size %d "
                                "--num-prompts %d" % (path, block, len(rows)))
    else:
        found["bench_flags"] = ("--dataset-name custom --dataset-path %s --disable-shuffle --custom-output-len -1 "
                                "--num-prompts %d" % (path, len(rows)))
    found.update(extra)
    return found


def main(argv=None):
    """Entry point of build.py."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("dataset", help="a dataset id of the cases, or list")
    parser.add_argument("--sessions", type=int, default=64, help="conversations or agent sessions")
    parser.add_argument("--requests", type=int, default=256, help="requests of a workload without sessions")
    parser.add_argument("--window", type=float, default=1200.0, help="seconds of a production trace")
    parser.add_argument("--max-len", type=int, default=0, help="the context a Claude Code trace is cut to")
    parser.add_argument("--turns", type=int, default=64, help="calls a Claude Code session keeps, 0 for all")
    parser.add_argument("--max-gap", type=float, default=30.0, help="seconds a pause between two calls is cut to")
    parser.add_argument("--max-out", type=int, default=1024, help="output tokens a Claude Code call is cut to")
    parser.add_argument("--tokenizer", default="Qwen/Qwen3-4B-Instruct-2507")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--serial", action="store_true",
                        help="send the sessions one after another instead of together (scenario order_ok)")
    parser.add_argument("--serial-gap", type=float, default=5.0, help="seconds between two serial sessions")
    parser.add_argument("--raw", default=RAW, help="where fetch.py put the raw files")
    parser.add_argument("--out", default=BUILT, help="where the built files go")
    args = parser.parse_args(argv)
    if args.dataset == "list":
        for name, spec in sorted(SPECS.items()):
            print(name, json.dumps(spec))
        for name, target in sorted(ALIASES.items()):
            print(name, "=", target)
        return 0
    spec = SPECS.get(ALIASES.get(args.dataset, args.dataset))
    if spec is None:
        raise SystemExit("no dataset %r; build.py list names them" % args.dataset)
    text = spec["kind"] in ("chat", "sonnet")
    tokenizer = load_tokenizer(args.tokenizer) if text else None
    rows, extra = BUILDERS[spec["kind"]](spec, args, tokenizer)
    if not rows:
        raise SystemExit("%s: no request fits" % args.dataset)
    if spec["kind"] == "cc" or spec.get("cut"):
        size = "s%d-l%d-t%d" % (args.sessions, args.max_len or spec["max_len"], args.turns)
        extra["max_len"] = args.max_len or spec["max_len"]
    elif spec["kind"] == "chat" or spec["kind"] == "agent":
        size = "s%d" % args.sessions
    elif spec["kind"] == "sonnet":
        size = "n%d" % args.requests
    else:
        size = "w%d" % int(args.window)
    if args.serial:
        if "session" not in rows[0]:
            raise SystemExit("%s: --serial needs sessions" % args.dataset)
        rows = serialize(rows, args.serial_gap)
        size += "-serial"
        extra["serial_gap_s"] = args.serial_gap
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "%s-%s%s.jsonl" % (args.dataset, size, "" if text else ".trace"))
    with open(path, "w") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    summary = summary_of(args.dataset, spec, rows, extra, os.path.relpath(path))
    with open(path[:-len(".jsonl")] + ".json", "w") as handle:
        json.dump(summary, handle, indent=1)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
