# Shared by every scenario: start an engine, wait for it, annotate Grafana, replay, snapshot
# Prometheus, stop and clean. Source it: `. "$(dirname "$0")/lib.sh"`.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
if [[ -f .env ]]; then
  set -a; . ./.env; set +a
fi
GRAFANA_URL=${GRAFANA_URL:-http://127.0.0.1:3000}
PROMETHEUS_URL=${PROMETHEUS_URL:-http://127.0.0.1:9090}
ENGINE_URL=${ENGINE_URL:-http://127.0.0.1:8000}
MAX_LEN=${MAX_LEN:-40960}
DISK_DIR=${DISK_DIR:-/var/lib/kvobs/kvcache}
COMPOSE=(docker compose)
SCENARIO=${SCENARIO:-$(basename "$0" .sh)}
RUN_ID="$SCENARIO-$(date -u +%Y%m%dT%H%M%SZ)"
ANNOTATION_ID=""
ENGINE_SERVICE=""

log() { echo "[$(date -u +%H:%M:%S)] $SCENARIO: $*" >&2; }

built() {  # built <weka|swe|exg> <size> [suffix]: the built file of a size, built if missing
  local id=$1 size=$2 suffix=${3:-} sessions turns
  case "$id-$size" in
    weka-small) sessions=5 turns=32 ;; swe-small) sessions=4 turns=16 ;; exg-small) sessions=5 turns=32 ;;
    weka-mid) sessions=20 turns=64 ;;  swe-mid) sessions=10 turns=64 ;;  exg-mid) sessions=30 turns=64 ;;
    weka-big) sessions=50 turns=64 ;;  swe-big) sessions=10 turns=0 ;;   exg-big) sessions=50 turns=64 ;;
    *) log "no size $size for $id"; return 2 ;;
  esac
  local file="workloads/built/$id-s$sessions-l$MAX_LEN-t$turns$suffix.trace.jsonl"
  if [[ ! -f "$file" ]]; then
    local flags=()
    [[ "$suffix" == "-serial" ]] && flags=(--serial)
    ${PYTHON:-python3} workloads/build.py "$id" --sessions "$sessions" --turns "$turns" --max-len "$MAX_LEN" \
      --seed 0 --max-gap 30 --max-out 1024 "${flags[@]}" >&2
  fi
  echo "$file"
}

engine_up() {  # engine_up <gpu|offload>; extra env (CPU_BYTES=...) is read by compose
  local profile=$1
  ENGINE_SERVICE="vllm-$profile"
  export PROFILE=$profile
  log "starting $ENGINE_SERVICE"
  "${COMPOSE[@]}" up -d prometheus grafana tier-exporter node-exporter files
  "${COMPOSE[@]}" --profile "$profile" up -d --force-recreate "$ENGINE_SERVICE" dcgm-exporter
  wait_health "${HEALTH_TIMEOUT:-900}"
}

engine_restart() {  # the same engine and the same disk tier, a new process
  log "restarting $ENGINE_SERVICE"
  "${COMPOSE[@]}" --profile "$PROFILE" restart "$ENGINE_SERVICE"
  wait_health "${HEALTH_TIMEOUT:-900}"
}

wait_health() {
  local timeout=${1:-900} waited=0
  until curl -fsS "$ENGINE_URL/health" >/dev/null 2>&1; do
    if (( waited >= timeout )); then
      log "engine not healthy after ${timeout}s"; "${COMPOSE[@]}" logs --tail 50 "$ENGINE_SERVICE" >&2; return 1
    fi
    sleep 5; waited=$((waited + 5))
  done
  log "engine healthy"
}

grafana() {  # grafana <method> <path> [json]
  curl -fsS -u "${GRAFANA_USER:-admin}:${GRAFANA_PASSWORD:-admin}" -H 'Content-Type: application/json' \
    -X "$1" "$GRAFANA_URL$2" ${3:+-d "$3"}
}

annotate_start() {  # annotate_start <text>: a region that annotate_end closes
  local now; now=$(( $(date +%s) * 1000 ))
  ANNOTATION_ID=$(grafana POST /api/annotations \
    "{\"time\": $now, \"timeEnd\": $now, \"tags\": [\"kvobs\", \"$SCENARIO\"], \"text\": \"$1\"}" \
    | python3 -c 'import json, sys; print(json.load(sys.stdin).get("id", ""))' || true)
  [[ -n "$ANNOTATION_ID" ]] || log "no Grafana annotation (is Grafana up?)"
}

annotate_end() {  # annotate_end <text>
  local now; now=$(( $(date +%s) * 1000 ))
  if [[ -n "$ANNOTATION_ID" ]]; then
    grafana PATCH "/api/annotations/$ANNOTATION_ID" "{\"timeEnd\": $now, \"text\": \"$1\"}" >/dev/null || true
  fi
}

annotate_point() {  # annotate_point <text>: one moment, as a phase change
  local now; now=$(( $(date +%s) * 1000 ))
  grafana POST /api/annotations "{\"time\": $now, \"tags\": [\"kvobs\", \"$SCENARIO\"], \"text\": \"$1\"}" \
    >/dev/null || true
}

replay() {  # replay <built file>: the client and the workload exporter, in the vLLM image
  log "replaying $1"
  SIZE=${SIZE:-} "${COMPOSE[@]}" --profile replay run --rm --name kvobs-replay \
    -e SIZE="${SIZE:-}" -e PROFILE="$PROFILE" -e SEC_MULT="${SEC_MULT:-1}" replay "$1"
}

snapshot() {  # snapshot: Prometheus's TSDB into recordings/<run id>
  sleep "${SNAPSHOT_SETTLE:-15}"
  local name
  name=$(curl -fsS -X POST "$PROMETHEUS_URL/api/v1/admin/tsdb/snapshot" \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["data"]["name"])')
  mkdir -p recordings
  "${COMPOSE[@]}" cp "prometheus:/prometheus/snapshots/$name" "recordings/$RUN_ID"
  "${COMPOSE[@]}" exec -T prometheus rm -rf "/prometheus/snapshots/$name" || true
  log "recorded recordings/$RUN_ID"
}

record_attempt() {  # record_attempt <result>: one line a try, kept in git
  printf '%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$SCENARIO" "${PRESET:-}" "$1" "recordings/$RUN_ID" \
    >> recordings/attempts.tsv
}

engine_down() {  # stop the engine and clear the disk tier and the DRAM tier mapping
  [[ -n "$ENGINE_SERVICE" ]] || return 0
  log "stopping $ENGINE_SERVICE and clearing the tiers"
  "${COMPOSE[@]}" --profile "$PROFILE" rm -sf "$ENGINE_SERVICE" >/dev/null || true
  docker run --rm -v "$DISK_DIR:/kvcache" -v /dev/shm:/dev/shm busybox \
    sh -c 'rm -rf /kvcache/* /dev/shm/vllm_offload_*.mmap' || true
  ENGINE_SERVICE=""
}

begin() {  # begin <profile> <text>
  trap 'engine_down' EXIT
  engine_up "$1"
  annotate_start "$2"
}

finish() {  # finish <result>
  annotate_end "$SCENARIO: $1"
  snapshot
  record_attempt "$1"
}
