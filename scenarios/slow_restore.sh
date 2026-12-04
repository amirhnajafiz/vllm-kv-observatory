#!/usr/bin/env bash
# P3 and P4, a restore slower than recompute: weka mid with the tiers, the tier device's reads
# limited to THROTTLE (default 50mb a second) through the engine container's blkio limit.
# Dashboard 3: restore under the break-even line, waiting by reason deferred, async lookup delay
# rising; dashboard 2: the TTFT heatmap moves up.
#
# Needs TIER_DEVICE (the block device under DISK_DIR) and cgroup v2 io control. Reads the page
# cache serves are not throttled: with DROP_CACHES=1 the script drops the host's page cache
# (sudo) between the two passes. Without root, run on a slower mount instead (NFS, a SATA disk).
. "$(dirname "$0")/lib.sh"
export SIZE=mid
: "${TIER_DEVICE:?set TIER_DEVICE in .env to the block device under DISK_DIR}"
export THROTTLE=${THROTTLE:-50mb}
COMPOSE=(docker compose -f compose.yaml -f scenarios/throttle.compose.yaml)
file=$(built weka mid)
begin offload "slow_restore: $(basename "$file"), tier reads at $THROTTLE/s"
code=0; replay "$file" || code=$?
if [[ "${DROP_CACHES:-0}" == "1" ]]; then
  sync; echo 3 | sudo tee /proc/sys/vm/drop_caches >/dev/null
fi
annotate_point "second pass: history on the throttled tier"
replay "$file" || code=$?
finish "replay exit $code"
