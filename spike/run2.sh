#!/bin/bash
# Spike 4.2, round 2: option D. Usage: bash spike/run2.sh 0|4
# Touches only the ldspike containers (D1-D4).
set -u
export MSYS_NO_PATHCONV=1
W=$1
SHA=$(git rev-parse --short HEAD)
dc() { docker compose -f spike/compose.yaml --env-file .env "$@"; }
b() { docker exec ldspike-spike-bench-1 python3 /spike/bench.py "$@" --sha "$SHA"; }
LOG=local/spike42/odoo2-$W

start() { # $1 workers, $2 dev
  SPIKE_WORKERS=$1 SPIKE_DEV=$2 dc up -d --force-recreate spike-odoo 2>&1 | tail -1
  for _ in $(seq 1 60); do
    docker exec ldspike-spike-odoo-1 curl -sf http://localhost:8069/web/health > /dev/null && break
    sleep 1
  done
  sleep 5
  b delay --label warmup --variants A2,D --rates 2 --count 6 > /dev/null
}
keep() { docker logs ldspike-spike-odoo-1 > "$LOG-$1.log" 2>&1; }
phase() {
  echo "== $(date +%T) $*"
  local free=$(($(df -k /c | tail -1 | awk '{print $4}') * 1024))
  if ((free < 20300000000)); then
    echo "== STOP: free disk $free"
    b mode --how ok
    docker start ldspike-spike-proxy-1 > /dev/null
    exit 3
  fi
}

b mode --how ok
start "$W" ""
phase delay; b delay --label "r2w$W" --variants D --rates 10,1
keep delay
phase latency; b latency --label "r2w$W" --variants 0,0b,A2,M,D --rounds 30
keep latency
phase concurrent; b concurrent --label "r2w$W" --variants 0,0b,A2,D
keep concurrent
phase faults; b faults --label "r2w$W" --variants D
phase locked; b locked --label "r2w$W" --variants D
phase busy; b busy --label "r2w$W" --variants D
keep faults
for how in refuse hang; do
  phase "outage $how"; b outage --label "r2w$W-$how" --how $how --variants D
  phase "pages $how"; b outage_pages --label "r2w$W-$how" --how $how --variants 0,0b,D
  sleep 70
done
phase "outage unknown name"
docker stop -t 1 ldspike-spike-proxy-1 > /dev/null
b outage_pages --label "r2w$W-name" --how ok --variants 0,0b,D
b burst --label "r2w$W-name-D" --variants D --count 40
docker start ldspike-spike-proxy-1 > /dev/null
sleep 75
b count --label "r2w$W-name-D"
keep outage
phase "kill with waiting events"
b mode --how refuse
b burst --label "r2w$W-kill-D" --variants D --count 40
docker kill ldspike-spike-odoo-1 > /dev/null
b mode --how ok
start "$W" ""
sleep 70
b count --label "r2w$W-kill-D"
keep kill
if [[ $W != 0 ]]; then
  phase die; b die --label "r2w$W" --variants D
  keep die
fi
phase done
