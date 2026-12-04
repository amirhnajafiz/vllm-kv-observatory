#!/usr/bin/env bash
# Builds the three workloads at one of three sizes: small (minutes, not saturated), mid (the live demo), big (hours).
#   workloads/build_size.sh small|mid|big MAX_LEN [extra build.py flags]
set -euo pipefail
SIZE=${1:?usage: build_size.sh small|mid|big MAX_LEN}
MAX_LEN=${2:?usage: build_size.sh small|mid|big MAX_LEN}
shift 2
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
case "$SIZE" in
  small) weka="--sessions 5 --turns 32";  swe="--sessions 4 --turns 16";  exg="--sessions 5 --turns 32" ;;
  mid)   weka="--sessions 20 --turns 64"; swe="--sessions 10 --turns 64"; exg="--sessions 30 --turns 64" ;;
  big)   weka="--sessions 50 --turns 64"; swe="--sessions 10 --turns 0";  exg="--sessions 50 --turns 64" ;;
  *) echo "build_size.sh: size is small, mid or big" >&2; exit 2 ;;
esac
for spec in "weka $weka" "swe $swe" "exg $exg"; do
  # shellcheck disable=SC2086
  $PY workloads/build.py $spec --max-len "$MAX_LEN" --seed 0 --max-gap 30 --max-out 1024 "$@"
done
