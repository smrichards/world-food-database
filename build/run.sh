#!/bin/bash
# The whole build: ./build/run.sh WORK_DIR DATE URL_PREFIX [full]
# Reads WORK/off.csv.gz and WORK/usda (unpacked CSVs), and WORK/previous (manifest.json, base-products.parquet) when there is a
# release to compare with. Writes WORK/out. Stops at the first problem.
set -euo pipefail
W=$(realpath "$1"); DAY=$2; URL=$3; FULL=${4:-}; cd "$(dirname "$0")"; mkdir -p "$W/out"
python3 extract_off.py "$W/off.csv.gz" "$W/off.parquet"
extra=(); [ -f ../data/recovered.parquet ] && extra+=(--recovered ../data/recovered.parquet); [ -f ../data/discontinued.parquet ] && extra+=(--also ../data/discontinued.parquet); [ -f ../data/photo_readings.parquet ] && extra+=(--photos ../data/photo_readings.parquet)
python3 clean.py "$W/off.parquet" "$W/products.parquet" "${extra[@]}"
python3 extract_usda.py "$W/usda" "$W/usda.parquet"
python3 slim_usda.py "$W/usda.parquet" "$W/usda_slim.parquet"
python3 clean.py "$W/usda_slim.parquet" "$W/usda_products.parquet" --source usda
python3 layer_usda.py "$W/usda_products.parquet" "$W/products.parquet" "$W/usda_layer.parquet"
python3 pack.py "$W/usda_layer.parquet" "$W/out/usda-$DAY.bwf" --layer USDA --date "$DAY"
python3 verify.py "$W/out/usda-$DAY.bwf" "$W/usda_layer.parquet"
if [ -n "$FULL" ] || [ ! -f "$W/previous/base-products.parquet" ]; then
  python3 release.py "$W/products.parquet" "$W/out" --url "$URL" --date "$DAY" --usda "$W/out/usda-$DAY.bwf"
  python3 verify.py "$W/out/world-$DAY.bwf" "$W/products.parquet"
  cp "$W/products.parquet" "$W/out/base-products.parquet"
else
  python3 release.py "$W/products.parquet" "$W/out" --url "$URL" --date "$DAY" --usda "$W/out/usda-$DAY.bwf" --base "$W/previous/base-products.parquet" --base-manifest "$W/previous/manifest.json"
fi
