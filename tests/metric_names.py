"""The vLLM metric names this repository relies on, and a diff against a real scrape.

    python tests/metric_names.py --diff docs/metrics_v0.32.0.txt     (make metrics)

Until a scrape of the pinned image is saved at docs/metrics_v0.32.0.txt, the reference is
the list below (taken from a scrape of v0.32.0 serving Qwen3-4B with the DRAM and fs tiers).
Once the file exists the tests
check dashboards and rules against it instead.
"""

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRAPE = os.path.join(ROOT, "docs", "metrics_v0.32.0.txt")
TIERING = "vllm:kv_offload_tiering_"

# Histograms are listed by base name.
EXPECTED_NAMES = {
    "vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:num_requests_waiting_by_reason",
    "vllm:num_requests_kv_fetch_by_stage", "vllm:kv_cache_usage_perc", "vllm:num_preemptions_total",
    "vllm:request_num_preemptions", "vllm:prefix_cache_queries_total", "vllm:prefix_cache_hits_total",
    "vllm:external_prefix_cache_queries_total", "vllm:external_prefix_cache_hits_total",
    "vllm:prompt_tokens_by_source_total", "vllm:prompt_tokens_cached_by_source_total", "vllm:prompt_tokens_total",
    "vllm:prompt_tokens_cached_total", "vllm:generation_tokens_total", "vllm:request_success_total",
    "vllm:time_to_first_token_seconds", "vllm:inter_token_latency_seconds",
    "vllm:request_time_per_output_token_seconds", "vllm:e2e_request_latency_seconds",
    "vllm:request_queue_time_seconds", "vllm:request_prefill_time_seconds", "vllm:request_decode_time_seconds",
    "vllm:request_inference_time_seconds", "vllm:request_prompt_tokens", "vllm:request_generation_tokens",
    "vllm:request_prefill_kv_computed_tokens", "vllm:admission_rejections_total",
    "vllm:kv_offload_total_bytes_total", "vllm:kv_offload_total_time_total", "vllm:kv_offload_load_bytes_total",
    "vllm:kv_offload_load_time_total", "vllm:kv_offload_store_bytes_total", "vllm:kv_offload_store_time_total",
    "vllm:kv_offload_allocation_failure_total", "vllm:kv_offload_cpu_cache_usage_perc",
    "vllm:kv_offload_cpu_cache_write_usage_perc", "vllm:kv_offload_cpu_cache_read_usage_perc",
    TIERING + "read_bytes_total", TIERING + "read_time_total", TIERING + "write_bytes_total",
    TIERING + "write_time_total", TIERING + "chunk_queries_total", TIERING + "chunk_hits_total",
    TIERING + "active_promotion_jobs", TIERING + "active_cascade_jobs",
    TIERING + "promotion_allocation_failures_total", TIERING + "cascade_job_failures_total",
    TIERING + "lookup_sync_delay_seconds", TIERING + "lookup_async_delay_seconds", "vllm:cache_config_info",
}

NAME = re.compile(r"\b(vllm:[a-z0-9_]+|kvobs_[a-z0-9_]+|kvobs:[a-z0-9_:]+|node_[a-z0-9_]+|DCGM_[A-Z0-9_]+|ALERTS)\b")
SUFFIXES = ("_bucket", "_sum", "_count")


def base(name):
    for suffix in SUFFIXES:
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return name


def scraped(path):
    """Metric base names in a /metrics text file."""
    names = set()
    with open(path) as handle:
        for line in handle:
            if line.startswith("# TYPE "):
                names.add(line.split()[2])
            elif line and not line.startswith("#"):
                match = re.match(r"([a-zA-Z_:][a-zA-Z0-9_:]*)", line)
                if match:
                    names.add(base(match.group(1)))
    # A counter's TYPE line may omit _total while its samples carry it.
    return names | {name + "_total" for name in names}


def known():
    return scraped(SCRAPE) if os.path.exists(SCRAPE) else EXPECTED_NAMES


def names_in(text):
    return {match for match in NAME.findall(text)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff", required=True, help="a saved /metrics text")
    args = parser.parse_args(argv)
    # `_created` series are the client library's creation timestamps, not metrics of their own.
    have = {name for name in scraped(args.diff) if name.startswith("vllm:") and "_created" not in name}
    missing = sorted(EXPECTED_NAMES - have)
    extra = sorted(name for name in have - EXPECTED_NAMES if not name.endswith("_total") or name[:-6] not in have)
    print("# Metric names: tests/metric_names.py against %s\n" % os.path.relpath(args.diff, ROOT))
    print("## Expected, not in the scrape (%d)\n" % len(missing))
    print("\n".join("- `%s`" % name for name in missing) or "none")
    print("\n## In the scrape, not expected (%d)\n" % len(extra))
    print("\n".join("- `%s`" % name for name in extra) or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
