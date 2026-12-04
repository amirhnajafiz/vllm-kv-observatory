#!/usr/bin/env bash
# P6, blind re-store: weka mid twice in a row with the tiers. Dashboard 3: write amplification
# above 1 on the second pass, the tier footprint flat while writes go on.
. "$(dirname "$0")/lib.sh"
export SIZE=mid
file=$(built weka mid)
begin offload "restore_churn: $(basename "$file") twice"
code=0; replay "$file" || code=$?
annotate_point "second pass"
replay "$file" || code=$?
finish "replay exit $code"
