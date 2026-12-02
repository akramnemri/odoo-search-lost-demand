#!/bin/bash
# Spike 4.2, round 2 repeat: the 4-worker latency test only. Usage: bash spike/run3.sh
set -u
export MSYS_NO_PATHCONV=1
SHA=$(git rev-parse --short HEAD)
dc() { docker compose -f spike/compose.yaml --env-file .env "$@"; }
b() { docker exec ldspike-spike-bench-1 python3 /spike/bench.py "$@" --sha "$SHA"; }
free=$(($(df -k /c | tail -1 | awk '{print $4}') * 1024))
((free < 20300000000)) && { echo "== STOP: free disk $free"; exit 3; }
b mode --how ok
SPIKE_WORKERS=4 SPIKE_DEV= dc up -d --force-recreate spike-odoo 2>&1 | tail -1
for _ in $(seq 1 60); do
  docker exec ldspike-spike-odoo-1 curl -sf http://localhost:8069/web/health > /dev/null && break
  sleep 1
done
sleep 5
b delay --label warmup --variants A2,D --rates 2 --count 6 > /dev/null
echo "== $(date +%T) latency"
docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}' | grep -v ldspike
b latency --label r2w4-repeat --variants 0,0b,A2,M,D --rounds 30
docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}' | grep -v ldspike
docker logs ldspike-spike-odoo-1 > local/spike42/odoo3-4-latency.log 2>&1
echo "== $(date +%T) done"
