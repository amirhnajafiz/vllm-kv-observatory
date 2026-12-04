#!/usr/bin/env bash
# The control: swe mid on the GPU cache alone. Offered and achieved both near 54 %: nothing to
# win, the engine is not at fault.
. "$(dirname "$0")/lib.sh"
export SIZE=mid
file=$(built swe mid)
begin gpu "low_reuse: $(basename "$file")"
code=0; replay "$file" || code=$?
finish "replay exit $code"
