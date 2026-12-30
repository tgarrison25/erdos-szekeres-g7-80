#!/bin/bash
# Rebuild the 4H+ formula and its top cubes from scratch and compare with certificate/. Needs python3, xz, sha256sum.
set -euo pipefail
cd "$(dirname "$0")"; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
python3 formula.py "$W/base.cnf"
python3 make_ax4.py "$W/base.cnf" "$W/base_ax4.cnf" 33
python3 top_cubes.py > "$W/top.icnf"
clauses() { grep -v '^c' "$1" | sha256sum | cut -c1-64; }
for f in base.cnf base_ax4.cnf top.icnf; do
  xz -dc ../certificate/$f.xz > "$W/want"
  [ "$(clauses "$W/$f")" = "$(clauses "$W/want")" ] && echo "OK    $f" || { echo "DIFFERENT $f"; exit 1; }
done
