#!/usr/bin/env bash
# Replays a built trace against a live vLLM with the client that produced the numbers of
# PLAN.md section 3, and runs the workload exporter beside it on the same clock.
#
#   make replay FILE=workloads/built/weka-s20-l8192-t64.trace.jsonl [SEC_MULT=1] [SIZE=mid]
#
# Meant to run in the vLLM image (compose service `replay`), so the client matches the
# server. Env: MODEL, TARGET (default http://vllm:8000), SEC_MULT, SIZE, PROFILE, PRESET,
# KV_BYTES_PER_TOKEN, OUT (default results/<file>-<time>).
set -euo pipefail

FILE=${1:?usage: replay.sh <built .trace.jsonl>}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
[[ -f "$FILE" ]] || FILE="$ROOT/$FILE"
[[ -f "$FILE" ]] || { echo "replay.sh: no file $1" >&2; exit 2; }
MODEL=${MODEL:?MODEL is not set}
TARGET=${TARGET:-http://vllm:8000}
SEC_MULT=${SEC_MULT:-1}
NAME=$(basename "$FILE" .trace.jsonl)
OUT=${OUT:-$ROOT/results/$NAME-$(date -u +%Y%m%dT%H%M%SZ)}
SIDECAR="${FILE%.jsonl}.json"
BLOCK=64
if [[ -f "$SIDECAR" ]]; then
  BLOCK=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("block", 64))' "$SIDECAR")
fi
mkdir -p "$OUT"

python3 "$ROOT/exporters/workload_exporter.py" "$FILE" --sec-mult "$SEC_MULT" --port "${EXPORTER_PORT:-9105}" \
  --size "${SIZE:-}" --profile "${PROFILE:-}" --preset "${PRESET:-}" \
  --kv-bytes-per-token "${KV_BYTES_PER_TOKEN:-0}" &
EXPORTER=$!
trap 'kill "$EXPORTER" 2>/dev/null || true' EXIT

status=0
vllm bench serve --backend openai --base-url "$TARGET" \
  --endpoint /v1/completions --model "$MODEL" --seed 0 --temperature 0 --ignore-eos \
  --max-concurrency 1024 --dataset-name timed_trace --dataset-path "$FILE" \
  --timed-trace-chunk-hash-size "$BLOCK" --timed-trace-sec-multiplier "$SEC_MULT" \
  --num-prompts "$(wc -l < "$FILE")" --save-result --save-detailed --result-dir "$OUT" \
  || status=$?

# Let Prometheus take the exporter's final values before it goes.
sleep 5
python3 "$ROOT/workloads/results.py" "$FILE" "$OUT" --sec-mult "$SEC_MULT" || true
echo "replay.sh: client exit $status, results in $OUT"
exit "$status"
