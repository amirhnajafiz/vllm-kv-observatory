#!/usr/bin/env bash
# P2, arrival order evicts the cache it needs: weka mid, sessions together, GPU cache alone.
# Dashboard 1: offered reuse near 92 %, achieved far below; tokens almost all local_compute.
. "$(dirname "$0")/lib.sh"
export SIZE=mid
file=$(built weka mid)
begin gpu "order_thrash: $(basename "$file")"
code=0; replay "$file" || code=$?
finish "replay exit $code"
