#!/bin/bash
# Spike 4.2, D5 (supervisor: "Go + D5"): the REAL Elasticsearch is stopped for 2 minutes while option D logs
# events to the spike42 test stream; then it is started again. Nothing is written to shop-events.
set -u
export MSYS_NO_PATHCONV=1
SHA=$(git rev-parse --short HEAD)
ES=odoo-search-lost-demand-elasticsearch-1
b() { docker exec ldspike-spike-bench-1 python3 /spike/bench.py "$@" --sha "$SHA"; }
real() { docker exec ldspike-spike-bench-1 python3 -c "import sys; sys.argv=['x']; exec(open('/spike/bench.py').read().split('if __name__')[0]); print(es('GET', '/shop-events/_count'))"; }
health() { docker inspect -f '{{.State.Health.Status}}' $ES; }

echo "== $(date +%T) before: real stream $(real), ES $(health)"
b mode --how ok
b delay --label d5 --variants D --rates 2 --count 300 > local/spike42/d5-delay.log 2>&1 &
sleep 10
echo "== $(date +%T) stop $ES"
docker stop $ES > /dev/null
sleep 120
echo "== $(date +%T) start $ES"
docker start $ES > /dev/null
for i in $(seq 1 120); do [[ $(health) == healthy ]] && break; sleep 5; done
echo "== $(date +%T) ES $(health)"
wait
cat local/spike42/d5-delay.log
sleep 90
b count --label d5
echo "== $(date +%T) after: real stream $(real), ES $(health)"
