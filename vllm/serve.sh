#!/usr/bin/env bash
# Builds the vLLM serve command from the environment and execs it.
#
#   MODEL       hub id                          MAX_LEN   context length
#   PROFILE     gpu | offload                   GPU_BLOCKS  auto or a block count
#   CPU_BYTES   DRAM tier size (offload)        GPU_MEMORY_UTILIZATION
#   KV_LOAD_FAILURE_POLICY  empty, recompute or fail (only if the release has it)
#   KV_EVENTS   1 to publish KV events on tcp://*:5557 (optional, unverified)
#   PORT        default 8000                    DRY_RUN=1 prints the command instead
#   CLEAN_SHM   1 to remove stale DRAM tier mappings first: only where /dev/shm is this
#               engine's own (compose sets it). Never on a host /dev/shm another engine uses.
set -euo pipefail

MODEL=${MODEL:?MODEL is not set}
MAX_LEN=${MAX_LEN:-40960}
PROFILE=${PROFILE:-gpu}
GPU_BLOCKS=${GPU_BLOCKS:-auto}
CPU_BYTES=${CPU_BYTES:-6442450944}
PORT=${PORT:-8000}
TIER_DIR=${TIER_DIR:-/kvcache}

export PYTHONHASHSEED=${PYTHONHASHSEED:-0}
export VLLM_HTTP_TIMEOUT_KEEP_ALIVE=${VLLM_HTTP_TIMEOUT_KEEP_ALIVE:-3600}

args=(vllm serve "$MODEL" --host 0.0.0.0 --port "$PORT" --enforce-eager
      --max-model-len "$MAX_LEN" --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION:-0.9}"
      --enable-prefix-caching)

if [[ "$GPU_BLOCKS" != "auto" ]]; then
  args+=(--num-gpu-blocks-override "$GPU_BLOCKS")
fi

case "$PROFILE" in
  gpu) ;;
  offload)
    transfer=$(CPU_BYTES="$CPU_BYTES" TIER_DIR="$TIER_DIR" POLICY="${KV_LOAD_FAILURE_POLICY:-}" python3 -c '
import json, os
# Without spec_name the connector builds a DRAM tier alone and ignores secondary_tiers.
config = {"kv_connector": "OffloadingConnector", "kv_role": "kv_both",
          "kv_connector_extra_config": {"spec_name": "TieringOffloadingSpec",
              "cpu_bytes_to_use": int(os.environ["CPU_BYTES"]),
              "secondary_tiers": [{"type": "fs", "root_dir": os.environ["TIER_DIR"], "locality": "LOCAL"}]}}
if os.environ["POLICY"]:
    config["kv_load_failure_policy"] = os.environ["POLICY"]
print(json.dumps(config))')
    args+=(--kv-transfer-config "$transfer")
    ;;
  *) echo "serve.sh: PROFILE must be gpu or offload, not $PROFILE" >&2; exit 2 ;;
esac

if [[ "${KV_EVENTS:-0}" == "1" ]]; then
  args+=(--kv-events-config
         '{"enable_kv_cache_events": true, "publisher": "zmq", "endpoint": "tcp://*:5557", "topic": "kv-events"}')
fi

if [[ "${DRY_RUN:-0}" == "1" ]]; then
  printf '%q ' "${args[@]}"; echo
  exit 0
fi

# A killed engine leaves its DRAM tier mapping behind on older releases.
if [[ "${CLEAN_SHM:-0}" == "1" ]]; then
  rm -f /dev/shm/vllm_offload_*.mmap 2>/dev/null || true
fi
exec "${args[@]}"
