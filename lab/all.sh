#!/bin/bash
# The whole experiment. The proxy arm runs on its own Sprite while the GitHub arms take turns on the other one.
cd "$(dirname "$0")/.."
RUN=${1:-r2}; L=lab/results
one(){ python3 -B lab/run.py "$@" --run "$RUN"; }
slow(){ one idle "$1" 20; one forced "$1" 20; one restore "$1" 10; one burst "$1" 3; }
slow proxy > $L/$RUN-slow-proxy.log 2>&1 &
( for i in $(seq 0 19); do one github direct 1 --start $i; one github proxy 1 --start $i; done
  for i in $(seq 0 4); do one github_restore direct 1 --start $i; one github_restore proxy 1 --start $i; done ) > $L/$RUN-github.log 2>&1
slow direct > $L/$RUN-slow-direct.log 2>&1
wait; echo finished
