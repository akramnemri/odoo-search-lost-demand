#!/bin/bash
# Spike 4.2: one campaign. Usage: bash spike/run.sh 0|4
# Touches only the ldspike containers (D1-D4).
set -u
export MSYS_NO_PATHCONV=1
W=$1
SHA=$(git rev-parse --short HEAD)
dc() { docker compose -f spike/compose.yaml --env-file .env "$@"; }
b() { docker exec ldspike-spike-bench-1 python3 /spike/bench.py "$@" --sha "$SHA"; }
ALL=A1,A2,B,C
LOG=local/spike42/odoo-$W
mkdir -p local/spike42

start() { # $1 workers, $2 dev
  SPIKE_WORKERS=$1 SPIKE_DEV=$2 dc up -d --force-recreate spike-odoo 2>&1 | tail -1
  for _ in $(seq 1 60); do
    docker exec ldspike-spike-odoo-1 curl -sf http://localhost:8069/web/health > /dev/null && break
    sleep 1
  done
  sleep 5
  b delay --label warmup --variants A2,C --rates 2 --count 6 > /dev/null # the first requests load Odoo
}
keep() { docker logs ldspike-spike-odoo-1 > "$LOG-$1.log" 2>&1; }
phase() {
  echo "== $(date +%T) $*"
  local free=$(($(df -k /c | tail -1 | awk '{print $4}') * 1024))
  if ((free < 20300000000)); then # the disk limit of the plan: stop, and leave the proxy working
    echo "== STOP: free disk $free"
    b mode --how ok
    docker start ldspike-spike-proxy-1 > /dev/null
    exit 3
  fi
}

b mode --how ok
start "$W" ""
phase delay; b delay --label "w$W" --variants $ALL --rates 10,1
phase control; b delay --label "w$W" --variants M --rates 1 --count 60
keep delay
phase latency; b latency --label "w$W" --variants 0,0b,A1,A2,B,C --rounds 30
keep latency
phase concurrent; b concurrent --label "w$W" --variants 0,0b,A1,A2,B,C
keep concurrent
phase faults; b faults --label "w$W" --variants $ALL,NAIVE
phase locked; b locked --label "w$W" --variants $ALL,NAIVE
phase mixed; b mixed --label "w$W"
phase busy; b busy --label "w$W" --variants A2,B,C
keep faults
for how in refuse hang; do
  phase "outage $how"; b outage --label "w$W-$how" --how $how --variants $ALL
  phase "pages $how"; b outage_pages --label "w$W-$how" --how $how --variants 0,0b,A1,A2,B,C
  sleep 70
done
phase "outage unknown name"
docker stop -t 1 ldspike-spike-proxy-1 > /dev/null
b outage_pages --label "w$W-name" --how ok --variants 0,0b,A1,A2,B,C
for v in A1 A2 B C; do b burst --label "w$W-name-$v" --variants $v --count 40; done
docker start ldspike-spike-proxy-1 > /dev/null
sleep 75
for v in A1 A2 B C; do b count --label "w$W-name-$v"; done
keep outage
phase "kill with waiting events"
for v in A1 A2 B C; do
  b mode --how refuse
  b burst --label "w$W-kill-$v" --variants $v --count 40
  docker kill ldspike-spike-odoo-1 > /dev/null
  b mode --how ok
  start "$W" ""
  b delay --label "w$W-afterkill" --variants A2 --rates 2 --count 2
  sleep 10
  b count --label "w$W-kill-$v"
done
if [[ $W != 0 ]]; then
  phase die; b die --label "w$W" --variants $ALL
  keep die
fi
phase "read-only"
start "$W" replica
b delay --label "w$W-ro" --variants A2,B,C,NAIVE --rates 2 --count 10 --path /spike/ro
keep ro
phase done
