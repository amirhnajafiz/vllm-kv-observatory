"""The workload, tier and KV events exporters on synthetic input."""

import json
import urllib.request

import attributes
import kv_events_collector
import promtext
import tier_exporter
import workload_exporter

ROWS = [
    {"timestamp": 0.0, "input_length": 128, "output_length": 4, "hash_ids": [1, 2], "session": 0},
    {"timestamp": 1.0, "input_length": 192, "output_length": 4, "hash_ids": [1, 2, 3], "session": 0},
    {"timestamp": 2.0, "input_length": 128, "output_length": 4, "hash_ids": [1, 9], "session": 1},
    {"timestamp": 70.0, "input_length": 64, "output_length": 4, "hash_ids": [1], "session": 0},
    {"timestamp": 71.0, "input_length": 256, "output_length": 4, "hash_ids": [1, 9, 10, 11], "session": 1},
]


def write_trace(tmp_path, rows=ROWS, name="weka-s2-l4096-t8.trace.jsonl", block=64):
    path = tmp_path / name
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    (tmp_path / name.replace(".jsonl", ".json")).write_text(json.dumps({"block": block}))
    return path


def test_kv_bytes_per_token_of_the_two_presets():
    qwen4b = {"num_hidden_layers": 36, "num_key_value_heads": 8, "head_dim": 128, "hidden_size": 2560,
              "num_attention_heads": 32, "torch_dtype": "bfloat16"}
    qwen06b = dict(qwen4b, num_hidden_layers=28, hidden_size=1024, num_attention_heads=16)
    assert workload_exporter.kv_bytes_per_token(qwen4b) == 147456
    assert workload_exporter.kv_bytes_per_token(qwen06b) == 114688


def test_offered_reuse_ends_at_the_attributes_table(tmp_path):
    path = write_trace(tmp_path)
    registry = workload_exporter.make_registry()
    offered = workload_exporter.Offered(registry, "weka", 64)
    for row in ROWS:
        offered.add(row)
    table = attributes.of_built(str(path), "unused")
    reusable = sum(registry.value("kvobs_offered_reusable_tokens_total", workload="weka", scope=scope)
                   for scope in ("session", "cross_session"))
    prompt = registry.value("kvobs_offered_prompt_tokens_total", workload="weka")
    assert round(reusable / prompt, 3) == table["prefix_reuse"]
    cross = registry.value("kvobs_offered_reusable_tokens_total", workload="weka", scope="cross_session")
    assert round(cross / prompt, 3) == table["cross_session"]
    assert registry.value("kvobs_offered_new_tokens_total", workload="weka") == prompt - reusable
    assert registry.value("kvobs_offered_requests_total", workload="weka") == 5


def test_sessions_active_and_distinct_tokens_follow_the_trace_clock():
    registry = workload_exporter.make_registry()
    offered = workload_exporter.Offered(registry, "weka", 64)
    for row in ROWS[:3]:
        offered.add(row)
    offered.tick(2.0)
    assert registry.value("kvobs_sessions_active", workload="weka") == 2
    offered.tick(61.5)
    assert registry.value("kvobs_sessions_active", workload="weka") == 1
    offered.tick(100.0)
    assert registry.value("kvobs_sessions_active", workload="weka") == 0
    assert registry.value("kvobs_session_distinct_tokens", workload="weka", stat="max") == 3 * 64


def test_run_sends_each_row_at_its_time_times_the_multiplier():
    now = [0.0]
    seen = []

    class Recorder(workload_exporter.Offered):
        def add(self, row):
            seen.append((now[0], row["timestamp"]))

    def sleep(seconds):
        now[0] += seconds

    offered = Recorder(workload_exporter.make_registry(), "weka", 64)
    workload_exporter.run(ROWS, offered, 2.0, clock=lambda: now[0], sleep=sleep)
    assert [at for at, _ in seen] == [0.0, 2.0, 4.0, 140.0, 142.0]


def test_the_exporter_serves_its_series_over_http(tmp_path):
    registry = workload_exporter.make_registry()
    registry.set("kvobs_kv_bytes_per_token", 147456)
    registry.set("kvobs_run_info", 1, workload="weka", size="small", profile="gpu", preset="demo")
    workload_exporter.publish_attributes(registry, "weka", str(write_trace(tmp_path)))
    offered = workload_exporter.Offered(registry, "weka", 64)
    offered.add(ROWS[0])
    server = promtext.serve(registry, 0, host="127.0.0.1")
    try:
        text = urllib.request.urlopen("http://127.0.0.1:%d/metrics" % server.server_address[1]).read().decode()
    finally:
        server.shutdown()
    assert 'kvobs_offered_prompt_tokens_total{workload="weka"} 128' in text
    assert 'kvobs_offered_reusable_tokens_total{workload="weka",scope="session"} 0' in text
    assert "kvobs_kv_bytes_per_token 147456" in text
    assert 'kvobs_run_info{workload="weka",size="small",profile="gpu",preset="demo"} 1' in text
    assert 'kvobs_workload_attribute{workload="weka",attribute="prefix_reuse"}' in text
    assert "# TYPE kvobs_offered_requests_total counter" in text


def test_workload_name_of_a_built_file():
    assert workload_exporter.workload_name("built/weka-s20-l8192-t64.trace.jsonl") == "weka"
    assert workload_exporter.workload_name("swe-s10-l8192-t0-serial.trace.jsonl") == "swe"


def test_tier_walk_counts_bytes_and_files(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b").mkdir()
    (tmp_path / "a" / "x.bin").write_bytes(b"0" * 100)
    (tmp_path / "a" / "b" / "y.bin").write_bytes(b"0" * 50)
    (tmp_path / "z.bin").write_bytes(b"0" * 7)
    assert tier_exporter.walk(str(tmp_path)) == (157, 3, False)
    assert tier_exporter.walk(str(tmp_path / "missing")) == (0, 0, False)
    ticks = iter(range(100))
    assert tier_exporter.walk(str(tmp_path), cap_s=0.5, clock=lambda: next(ticks))[2] is True
    registry = tier_exporter.make_registry()
    tier_exporter.update(registry, str(tmp_path), "1:fs", 3.0)
    assert registry.value("kvobs_tier_bytes", tier="1:fs") == 157
    assert registry.value("kvobs_tier_files", tier="1:fs") == 3


def test_histogram_renders_cumulative_buckets():
    registry = promtext.Registry()
    registry.histogram("h_seconds", "test", [1, 10], ["medium"])
    for value in (0.5, 5, 50):
        registry.observe("h_seconds", value, medium="GPU")
    text = registry.render()
    assert 'h_seconds_bucket{medium="GPU",le="1"} 1' in text
    assert 'h_seconds_bucket{medium="GPU",le="10"} 2' in text
    assert 'h_seconds_bucket{medium="GPU",le="+Inf"} 3' in text
    assert 'h_seconds_count{medium="GPU"} 3' in text


def test_kv_events_count_residency_restores_and_prefix_heads(tmp_path):
    registry = promtext.Registry()
    blocks = kv_events_collector.Blocks(registry)
    log = kv_events_collector.HourlyLog(str(tmp_path))
    apply = kv_events_collector.apply
    apply(blocks, log, 100.0, [("BlockStored", {"block_hashes": [b"\x01", b"\x02"], "parent_block_hash": None})])
    apply(blocks, log, 101.0, [("BlockStored", {"block_hashes": [b"\x03"], "parent_block_hash": b"\x02"})])
    apply(blocks, log, 102.0, [("BlockStored", {"block_hashes": [b"\x09"], "parent_block_hash": None})])
    assert registry.value("kvobs_blocks_resident", medium="GPU") == 4
    apply(blocks, log, 110.0, [("BlockRemoved", {"block_hashes": [b"\x03"]})])
    assert registry.value("kvobs_blocks_resident", medium="GPU") == 3
    apply(blocks, log, 130.0, [("BlockStored", {"block_hashes": [b"\x03"], "parent_block_hash": b"\x02"})])
    assert registry.value("kvobs_block_restores_total", medium="GPU") == 1
    assert registry.value("kvobs_block_stores_total", medium="GPU") == 5
    assert registry.value("kvobs_block_removals_total", medium="GPU") == 1
    # Three store events under the head 01, one under 09.
    assert registry.value("kvobs_prefix_rank_requests", rank=1) == 3
    assert registry.value("kvobs_prefix_rank_requests", rank=2) == 1
    assert registry.value("kvobs_prefix_rank_requests", rank=20) == 0
    text = registry.render()
    assert 'kvobs_block_residency_seconds_bucket{medium="GPU",le="10"} 1' in text
    assert 'kvobs_block_reuse_gap_seconds_bucket{medium="GPU",le="30"} 1' in text
    assert list(tmp_path.glob("kv-events-*.jsonl.gz"))


def test_kv_events_decode_the_v0_32_layout_of_tagged_maps():
    import pytest

    msgpack = pytest.importorskip("msgpack")
    payload = msgpack.packb([12.5, [
        {"type": "BlockStored", "block_hashes": [1, 2], "parent_block_hash": None, "token_ids": [5] * 16,
         "block_size": 16, "lora_id": None, "medium": "GPU", "lora_name": None},
        {"type": "BlockRemoved", "block_hashes": [1], "medium": "CPU"},
        {"type": "AllBlocksCleared"}], None])
    ts, events = kv_events_collector.decode_batch(payload)
    assert ts == 12.5
    assert [kind for kind, _ in events] == ["BlockStored", "BlockRemoved", "AllBlocksCleared"]
    assert events[0][1]["block_hashes"] == [1, 2] and events[1][1]["medium"] == "CPU"


def test_kv_events_decode_the_older_array_layout():
    import pytest

    msgpack = pytest.importorskip("msgpack")
    payload = msgpack.packb([12.5, [["BlockStored", [1, 2], None, [5] * 32, 16, None, "GPU"],
                                    ["BlockRemoved", [1], "GPU"], ["AllBlocksCleared"]], 0])
    ts, events = kv_events_collector.decode_batch(payload)
    assert ts == 12.5
    assert events[0] == ("BlockStored", {"block_hashes": [1, 2], "parent_block_hash": None, "token_ids": [5] * 32,
                                         "block_size": 16, "lora_id": None, "medium": "GPU"})
    assert events[1] == ("BlockRemoved", {"block_hashes": [1], "medium": "GPU"})
    assert events[2] == ("AllBlocksCleared", {})
