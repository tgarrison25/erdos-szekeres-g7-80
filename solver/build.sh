#!/bin/bash
# Build the two tools the run used into solver/bin/: CaDiCaL 3.0.0 (the solver, writes LRAT proofs) and frat-rs (the
# LRAT checker), at the exact commits of the run. Needs git, a C/C++ compiler and Rust's cargo 1.78 or newer.
set -euo pipefail
cd "$(dirname "$0")"; mkdir -p bin build; J=${JOBS:-4}
get() { [ -d "build/$1" ] || git clone -q "$2" "build/$1"; git -C "build/$1" checkout -q "$3"; }
get cadical https://github.com/arminbiere/cadical 7b99c07f0bcab5824a5a3ce62c7066554017f641
(cd build/cadical && ./configure && make -j"$J") > build/cadical.log 2>&1 || { tail -20 build/cadical.log; exit 1; }
cp build/cadical/build/cadical bin/cadical.real
# the run's options (Heule and Scheucher, TACAS 2024, Sec. 6): bin/cadical is CaDiCaL with them switched on
cat > bin/cadical <<'W'
#!/bin/sh
exec "$(dirname "$0")/cadical.real" --sat --reducetarget=10 --forcephase --phase=0 "$@"
W
chmod +x bin/cadical
get frat https://github.com/digama0/frat aa18581497830b49a6ab6cbc9e0dc778c14885b5
cp frat-Cargo.lock build/frat/Cargo.lock   # the run's exact crate versions
(cd build/frat && cargo build --release --locked) > build/frat.log 2>&1 || { tail -20 build/frat.log; exit 1; }
cp build/frat/target/release/frat-rs bin/
echo "built CaDiCaL $(bin/cadical.real --version) and frat-rs in $PWD/bin"
