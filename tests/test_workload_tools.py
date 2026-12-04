"""build.py's additions (names, --serial), results.py and the wedge detector of hol_prompts.py."""

import json

import build
import hol_prompts

import results


def test_serial_puts_each_session_after_the_last():
    rows = [
        {"timestamp": 0.0, "session": 0, "turn": 0}, {"timestamp": 0.0, "session": 1, "turn": 0},
        {"timestamp": 3.0, "session": 0, "turn": 1}, {"timestamp": 10.0, "session": 1, "turn": 1},
    ]
    found = build.serialize(rows, gap=5.0)
    assert [(row["session"], row["timestamp"]) for row in found] == [(0, 0.0), (0, 3.0), (1, 8.0), (1, 18.0)]


def test_the_three_workloads_build_under_their_own_names(tmp_path):
    raw = tmp_path / "raw" / "weka-cc-traces"
    raw.mkdir(parents=True)
    requests = [{"t": 0.0, "type": "s", "in": 100, "out": 5, "hash_ids": [0, 1]},
                {"t": 2.0, "type": "s", "in": 200, "out": 5, "hash_ids": [0, 1, 2, 3]}]
    line = json.dumps({"id": "x", "block_size": 64, "hash_id_scope": "local", "requests": requests})
    (raw / "traces.jsonl").write_text(line + "\n" + line + "\n")
    out = tmp_path / "built"
    assert build.main(["weka", "--sessions", "2", "--turns", "8", "--max-len", "4096", "--raw", str(tmp_path / "raw"),
                       "--out", str(out), "--serial"]) == 0
    path = out / "weka-s2-l4096-t8-serial.trace.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [row["timestamp"] for row in rows] == [0.0, 2.0, 7.0, 9.0]
    sidecar = json.loads((out / "weka-s2-l4096-t8-serial.trace.json").read_text())
    assert sidecar["dataset"] == "weka" and sidecar["block"] == 64 and sidecar["serial_gap_s"] == 5.0
    assert build.ALIASES == {"weka": "d17", "swe": "d16", "exg": "d18"}


def test_results_join_the_client_detail_with_the_trace():
    rows = [{"timestamp": 0.0, "input_length": 10, "output_length": 2, "session": 0, "turn": 0},
            {"timestamp": 1.5, "input_length": 20, "output_length": 2, "session": 0, "turn": 1}]
    found = results.join(rows, {"ttfts": [0.25, 0.0], "errors": ["", "timeout"]}, sec_mult=2.0)
    assert found[0]["arrival_s"] == 0.0 and found[0]["ttft_s"] == 0.25 and found[0]["ok"]
    assert found[1]["arrival_s"] == 3.0 and found[1]["ttft_s"] is None and not found[1]["ok"]


def test_a_stall_needs_a_queue_nothing_running_and_no_token():
    before = {"vllm:generation_tokens_total": 100, "vllm:prompt_tokens_total": 1000}
    wedged = dict(before, **{"vllm:num_requests_waiting": 4, "vllm:num_requests_running": 0})
    assert hol_prompts.stalled(wedged, before)
    assert not hol_prompts.stalled(dict(wedged, **{"vllm:num_requests_waiting": 0}), before)
    assert not hol_prompts.stalled(dict(wedged, **{"vllm:generation_tokens_total": 101}), before)
    assert not hol_prompts.stalled(dict(wedged, **{"vllm:num_requests_running": 1}), before)


def test_the_prompts_are_the_same_on_every_pass():
    assert hol_prompts.prompts(3, 50, seed=0) == hol_prompts.prompts(3, 50, seed=0)
    first = hol_prompts.prompts(3, 50, seed=0)
    assert len({tuple(p) for p in first}) == 3
