#!/usr/bin/env bash
# P1, the head-of-line wedge. Dashboard 2: running 0, waiting above 0, completed_waiting above 0,
# output flat; KvHeadOfLineWedge fires. Timing dependent: if three tries do not wedge, lower
# GPU_BLOCKS until one prompt's load takes over half the free blocks, and raise CONCURRENCY.
. "$(dirname "$0")/lib.sh"
export CPU_BYTES=${HOL_CPU_BYTES:-1073741824}
PROMPTS=${PROMPTS:-24} TOKENS=${TOKENS:-5600} CONCURRENCY=${CONCURRENCY:-4} IDLE=${IDLE:-120}

phase() {  # phase <n>: send the prompts; 0 finished, 3 wedged
  annotate_point "phase $1"
  local code=0
  python3 scenarios/hol_prompts.py --url "$ENGINE_URL" --model "$MODEL" --prompts "$PROMPTS" --tokens "$TOKENS" \
    --concurrency "$CONCURRENCY" --idle "$IDLE" || code=$?
  return "$code"
}

begin offload "hol_wedge: $PROMPTS prompts of $TOKENS tokens, $CONCURRENCY at a time, DRAM $CPU_BYTES bytes"
result="no wedge"
for step in 1 2 restart 3; do
  if [[ "$step" == restart ]]; then engine_restart; continue; fi
  code=0; phase "$step" || code=$?
  if (( code == 3 )); then result="wedged in phase $step"; break; fi
  if (( code != 0 )); then result="phase $step failed ($code)"; break; fi
done
log "$result"
finish "$result"
