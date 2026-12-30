#!/bin/bash
# The whole pipeline on a small case, about a minute: g(6) <= 17 (every 17 points hold a convex hexagon), split, solved
# and certified the way 4H+ was. Run build.sh first.
set -euo pipefail
cd "$(dirname "$0")"; S=$PWD; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT; cd "$W"
python3 "$S/../encoder/sat_apex.py" 8 2 6 g6                       # 17 points with the apex, no convex hexagon
python3 "$S/direct_cubes.py" 17 4 top.icnf > /dev/null             # top cubes: the 4 middle window bits
python3 "$S/c3.py" init run --cnf g6.cnf --top top.icnf --caps "${CAP:-30000c}"
python3 - "$S" <<'P'
import json, sys
c = json.load(open('run/config.json'))
c.update(splitter={'module': sys.argv[1] + '/splitbits.py', 'n': 17, 'wd': 3}, inherit_len=5)
json.dump(c, open('run/config.json', 'w'), indent=1)
P
python3 "$S/c3.py" work run --workers "${WORKERS:-4}" --min-free 1 --poll 1 --scratch "$W" > work.log 2>&1 || { tail work.log; exit 1; }
python3 "$S/c3.py" audit run
