#!/usr/bin/env bash
# P5, a landed promotion evicted before use: the three phases of hol_wedge with a 4 GiB DRAM tier.
# Dashboard 3: promotion allocation failures above 0, tier reads without matching GPU loads.
export HOL_CPU_BYTES=${HOL_CPU_BYTES:-4294967296}
export SCENARIO=lost_promotion
exec bash "$(dirname "$0")/hol_wedge.sh"
