#!/usr/bin/env bash
# The contrast to P2: the same weka mid calls with the sessions one after another
# (build.py --serial). Achieved reuse rises to the offered line on the same engine.
. "$(dirname "$0")/lib.sh"
export SIZE=mid
file=$(built weka mid -serial)
begin gpu "order_ok: $(basename "$file")"
code=0; replay "$file" || code=$?
finish "replay exit $code"
