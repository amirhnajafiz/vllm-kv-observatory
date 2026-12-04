"""workloads/build.py: the workloads as the bench client reads them."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workloads"))

import build  # noqa: E402


class Words:
    """A tokenizer of whitespace separated words."""

    class Encoded:
        def __init__(self, ids):
            self.ids = ids

    def encode(self, text, add_special_tokens=False):
        return self.Encoded(text.split())

    def decode(self, ids):
        return " ".join(ids)


def args_for(tmp_path, **more):
    found = dict(raw=str(tmp_path), seed=0, sessions=2, requests=4, window=10.0)
    found.update(more)
    return argparse.Namespace(**found)


def test_chat_rows_are_round_robin_and_each_turn_extends_the_last(tmp_path):
    raw = tmp_path / "sharegpt"
    raw.mkdir()
    data = []
    for c in range(3):
        turns = []
        for t in range(3):
            turns.append({"from": "human", "value": "question %d %d" % (c, t)})
            turns.append({"from": "gpt", "value": "answer %d %d with words" % (c, t)})
        data.append({"conversations": turns})
    data.append({"conversations": [{"from": "human", "value": "alone"}]})
    (raw / "ShareGPT_V3_unfiltered_cleaned_split.json").write_text(json.dumps(data))
    spec = dict(source="sharegpt", turns=3, system=8, max_len=4096)
    rows, extra = build.build_chat(spec, args_for(tmp_path), Words())
    assert [(row["session"], row["turn"]) for row in rows] == [(0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2)]
    system = build.system_text(Words(), 8)
    assert len(system.split()) == 8
    for row in rows:
        assert row["prompt"].startswith(system)
    first = [row for row in rows if row["session"] == 0]
    assert first[1]["prompt"].startswith(first[0]["prompt"])
    assert first[2]["prompt"].startswith(first[1]["prompt"])
    assert extra["sessions"] == 2
    with pytest.raises(SystemExit):
        build.build_chat(spec, args_for(tmp_path, sessions=9), Words())


def test_a_long_message_is_cut_to_the_cap():
    text = " ".join(["w"] * (build.MESSAGE_CAP + 40))
    assert len(build.clip(Words(), text, build.MESSAGE_CAP).split()) == build.MESSAGE_CAP


def test_mooncake_keeps_the_window_and_drops_what_the_context_cannot_hold(tmp_path):
    raw = tmp_path / "mooncake-conversation"
    raw.mkdir()
    entries = [
        {"timestamp": 0, "input_length": 1024, "output_length": 10, "hash_ids": [1, 2]},
        {"timestamp": 3000, "input_length": 1500, "output_length": 10, "hash_ids": [1, 2]},
        {"timestamp": 6000, "input_length": 9000, "output_length": 10, "hash_ids": [7]},
        {"timestamp": 60000, "input_length": 512, "output_length": 10, "hash_ids": [1]},
    ]
    (raw / "conversation_trace.jsonl").write_text("\n".join(json.dumps(entry) for entry in entries))
    spec = dict(source="mooncake-conversation", max_len=4096)
    rows, extra = build.build_mooncake(spec, args_for(tmp_path), None)
    assert [row["input_length"] for row in rows] == [1024, 1500]
    assert extra["dropped_over_context"] == 1
    assert rows[0]["hash_ids"] == [1, 2]
    # 1500 tokens need three blocks: the two shared ones and a new one.
    assert rows[1]["hash_ids"][:2] == [1, 2] and len(rows[1]["hash_ids"]) == 3


def test_agent_ids_follow_the_growth_of_the_input(tmp_path, monkeypatch):
    sessions = [
        ("smolagents_code", "bench", [(0.0, 1000, 5), (2.0, 2000, 5), (5.0, 600, 5)]),
        ("smolagents_code", "bench", [(0.0, 700, 5)]),
        ("other", "bench", [(0.0, 700, 5)]),
    ]
    monkeypatch.setattr(build, "agent_sessions", lambda raw_dir: iter(sessions))
    spec = dict(source="agent-traces", field="harness", match="smolagents", max_len=65536)
    rows, extra = build.build_agent(spec, args_for(tmp_path), None)
    assert extra["sessions"] == 2
    long = sorted((row for row in rows if len([r for r in rows if r["session"] == row["session"]]) == 3),
                  key=lambda row: row["turn"])
    # The second call keeps the first as its prefix; the third shrank, so the head alone.
    assert long[1]["hash_ids"][:2] == long[0]["hash_ids"]
    assert long[2]["hash_ids"] == long[0]["hash_ids"][:2]
    assert [row["timestamp"] for row in long] == [0.0, 2.0, 5.0]
    with pytest.raises(SystemExit):
        build.build_agent(dict(spec, match="nothing"), args_for(tmp_path), None)


def test_a_cut_agent_spec_is_cut_as_a_claude_code_trace(tmp_path, monkeypatch):
    """d18: the Exgentic runs cut as d16 and d17 are, so they share one suite."""
    calls = [(0.0, 1000, 5), (100.0, 2000, 3000), (101.0, 5000, 5), (102.0, 6000, 5)]
    monkeypatch.setattr(build, "agent_sessions", lambda raw_dir: iter([("h", "swebench", calls)]))
    spec = dict(source="agent-traces-v2", field="benchmark", match="swebench", max_len=131072, block=64, cut=True)
    args = args_for(tmp_path, sessions=1, max_len=4096, turns=3, max_gap=30.0, max_out=1024)
    rows, extra = build.build_agent(spec, args, None)
    # Three turns kept, the pause cut to 30 s, the output to 1024, the third clipped to the context.
    assert [row["timestamp"] for row in rows] == [0.0, 30.0, 31.0]
    assert [row["output_length"] for row in rows] == [5, 1024, 5]
    assert rows[2]["input_length"] == 4096 - 5
    assert len(rows[0]["hash_ids"]) == -(-1000 // 64)
    assert extra["block"] == 64 and extra["clipped_to_context"] == 1 and extra["max_len"] == 4096


def cc_line(scope, requests, block=64):
    return json.dumps({"id": "x", "block_size": block, "hash_id_scope": scope, "requests": requests})


def test_cc_flattens_sub_agents_cuts_pauses_and_clips_to_the_context(tmp_path):
    raw = tmp_path / "weka-cc-traces"
    raw.mkdir()
    main = [
        {"t": 0.0, "type": "s", "in": 100, "out": 5, "hash_ids": [0, 1]},
        {"t": 2.0, "type": "s", "in": 200, "out": 5, "hash_ids": [0, 1, 2, 3]},
        {"t": 3.0, "type": "subagent", "requests": [{"t": 3.5, "in": 64, "out": 5, "hash_ids": [9]}]},
        {"t": 500.0, "type": "s", "in": 400, "out": 50, "hash_ids": [0, 1, 2, 3, 4, 5, 6]},
    ]
    (raw / "traces.jsonl").write_text(cc_line("local", main) + "\n" + cc_line("local", main) + "\n")
    spec = dict(kind="cc", source="weka-cc-traces", file="traces.jsonl", max_len=131072)
    args = args_for(tmp_path, sessions=2, max_len=256, turns=0, max_gap=30.0, max_out=40)
    rows, extra = build.build_cc(spec, args, None)
    assert extra["block"] == 64 and extra["sessions"] == 2
    one = sorted((row for row in rows if row["session"] == 0), key=lambda row: row["turn"])
    assert [row["timestamp"] for row in one] == [0.0, 2.0, 3.5, 33.5]
    assert [row["sub"] for row in one] == [False, False, True, False]
    # The last call is cut to the context and its output to max_out, keeping its first blocks.
    assert one[3]["output_length"] == 40 and one[3]["input_length"] == 216
    # 216 tokens need four 64 token blocks: the second call's four.
    assert one[3]["hash_ids"] == one[1]["hash_ids"]
    # Ids local to a session never meet the other session's.
    two = [row for row in rows if row["session"] == 1]
    assert not set(one[0]["hash_ids"]) & set(two[0]["hash_ids"])
    assert extra["clipped_to_context"] == 2


def test_cc_reads_the_python_literal_fields_and_keeps_global_ids(tmp_path):
    raw = tmp_path / "swebench-cc-traces"
    raw.mkdir()
    requests = [{"t": 0.0, "type": "s", "in": 128, "out": 1, "hash_ids": [1, 2]}]
    line = json.dumps({"id": "y", "block_size": "64", "hash_id_scope": "global", "requests": repr(requests)})
    (raw / "train.jsonl").write_text(line + "\n")
    spec = dict(kind="cc", source="swebench-cc-traces", file="train.jsonl", max_len=131072)
    rows, _ = build.build_cc(spec, args_for(tmp_path, sessions=1, max_len=0, turns=64, max_gap=30.0, max_out=1024),
                             None)
    assert rows[0]["hash_ids"] == [1, 2]
    with pytest.raises(SystemExit):
        build.build_cc(spec, args_for(tmp_path, sessions=2, max_len=0, turns=64, max_gap=30.0, max_out=1024), None)


def test_attributes_count_prefix_reuse_and_the_cross_session_share(tmp_path):
    import attributes

    rows = [
        {"timestamp": 0.0, "input_length": 128, "output_length": 4, "hash_ids": [1, 2], "session": 0},
        {"timestamp": 1.0, "input_length": 192, "output_length": 4, "hash_ids": [1, 2, 3], "session": 0},
        {"timestamp": 2.0, "input_length": 128, "output_length": 4, "hash_ids": [1, 9], "session": 1},
    ]
    path = tmp_path / "d99-s2.trace.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    (tmp_path / "d99-s2.trace.json").write_text(json.dumps({"block": 64}))
    found = attributes.of_built(str(path), "unused")
    # 128 of the second call and 64 of the third were sent before: 192 of 448.
    assert found["prefix_reuse"] == round(192 / 448.0, 3)
    assert found["cross_session"] == round(64 / 448.0, 3)
    assert found["sessions"] == 2 and found["distinct_tokens"] == 4 * 64
    assert found["duration_s"] == 2.0


def test_attributes_count_reuse_in_a_trace_without_sessions(tmp_path):
    import attributes

    rows = [
        {"timestamp": 0.0, "input_length": 1024, "output_length": 4, "hash_ids": [1, 2]},
        {"timestamp": 1.0, "input_length": 1024, "output_length": 4, "hash_ids": [1, 2]},
    ]
    path = tmp_path / "d98-w10.trace.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    found = attributes.of_built(str(path), "unused")
    assert found["prefix_reuse"] == 0.5 and found["cross_session"] == 0.0


def test_attributes_compare_each_turn_with_the_last_of_its_session(tmp_path):
    import attributes

    rows = [
        {"timestamp": 0.0, "input_length": 192, "output_length": 4, "hash_ids": [1, 2, 3], "session": 0},
        {"timestamp": 1.0, "input_length": 256, "output_length": 4, "hash_ids": [1, 2, 3, 4], "session": 0},
        {"timestamp": 2.0, "input_length": 256, "output_length": 4, "hash_ids": [1, 7, 8, 9], "session": 0},
        {"timestamp": 3.0, "input_length": 64, "output_length": 4, "hash_ids": [1], "session": 0},
        {"timestamp": 4.0, "input_length": 128, "output_length": 4, "hash_ids": [5, 6], "session": 1},
    ]
    path = tmp_path / "d97-s2.trace.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    (tmp_path / "d97-s2.trace.json").write_text(json.dumps({"block": 64}))
    found = attributes.of_built(str(path), "unused")
    # Turn 2 keeps all of turn 1 and adds a block, turn 3 departs after one
    # block, turn 4 is the head alone: shares 192/256, 64/256 and 64/64.
    assert found["last_turn_mean"] == round((0.75 + 0.25 + 1.0) / 3, 3)
    assert found["last_turn_p50"] == 0.75
    assert found["new_per_turn_p50"] == 64
    assert found["departs_at_p50"] == 64
    assert found["shrink_share"] == round(1 / 3.0, 3)
    assert found["session_tokens_p50"] == 7 * 64


def test_attributes_leave_the_turn_columns_empty_without_sessions(tmp_path):
    import attributes

    path = tmp_path / "d96-w10.trace.jsonl"
    path.write_text(json.dumps({"timestamp": 0.0, "input_length": 64, "output_length": 4, "hash_ids": [1]}) + "\n")
    found = attributes.of_built(str(path), "unused")
    assert found["last_turn_p50"] == "" and found["session_tokens_p50"] == ""
