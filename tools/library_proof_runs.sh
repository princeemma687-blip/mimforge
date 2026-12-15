#!/bin/bash
# Fresh app-station runs for library practicals. Each run: throwaway
# Firebase user -> analyse -> approve -> build -> export (proof_run.py).
set -u
cd ~/workspace/mimforge-v2
export LD_LIBRARY_PATH=$HOME/workspace/.tools/qt-libs
export QT_QPA_PLATFORM=offscreen
export TMPDIR=$HOME/workspace/.tools/tmp
export PYTHONPATH=$HOME/.local/lib/python3.12/site-packages:src
mkdir -p "$TMPDIR"
PY=/tmp/mfvenv/bin/python
OUT=~/workspace/mimforge-audit/v2-proof
VID=~/workspace/your_files/mimforge-test-videos

run() {
  name=$1; video=$2; title=$3
  echo "=== RUN $name ($video) $(date -u +%H:%M:%S) ==="
  export MIMFORGE_V2_HOME=$HOME/workspace/.tools/libproof-home-$name
  rm -rf "$MIMFORGE_V2_HOME"
  $PY tools/proof_run.py "$video" "$title" "$OUT/$name" 2>&1 | tail -n 25
  # harvest app-saved frames/thumbs from the run's own store
  pid=$($PY -c "import json;print(json.load(open('$OUT/$name/PROVENANCE.json'))['project_id'])" 2>/dev/null)
  if [ -n "$pid" ]; then
    mkdir -p "$OUT/$name/store-frames"
    cp "$MIMFORGE_V2_HOME/projects/$pid"/frame_*.jpg "$OUT/$name/store-frames/" 2>/dev/null
    cp "$MIMFORGE_V2_HOME/projects/$pid/render" -r "$OUT/$name/store-render" 2>/dev/null
    echo "frames harvested: $(ls "$OUT/$name/store-frames" 2>/dev/null | wc -l)"
  fi
}

run ironing-lib1  "$VID/ironing-task.mp4"        "Ironing Practical"
run hammer-lib1   "$VID/hammer-uhd.mp4"          "Hammering a Nail Practical"
run pendulum-lib1 "$VID/ballistic-pendulum.mp4"  "Ballistic Pendulum Practical"
run chai-lib1     ~/workspace/proactivity/mimforge-second-test-2026-12-13/chai-pouring-task.mp4 "Chai Pouring Practical"
run football-lib1 "$VID/football-task.mp4"       "Football Juggling Practical"
echo "=== ALL LIBRARY RUNS DONE $(date -u +%H:%M:%S) ==="
