#!/bin/bash
# Sim test 2: Restream 401 at the end -> StopStream must wait until channels are confirmed OFF;
# engine started late (after T+late limit for a second night) must NOT StartStream.
set -u
D=/tmp/rr_sim2; ROOT=$(cd "$(dirname "$0")/.." && pwd); APP=$ROOT/app
python3 $ROOT/tests/setup_sim.py $D 30 >/dev/null
python3 - <<PY
import json;p='$D/config.json';c=json.load(open(p));c['api']['port']=18766;json.dump(c,open(p,'w'))
PY
rm -f /tmp/rr_sim2_sink.jsonl; echo 'http://127.0.0.1:18799/hook' > $D/webhook_url; cp /tmp/rr_sim/webhook_secret $D/
cd $APP; python3 rerun_app.py --data $D --sim run > /tmp/rr_sim2.out 2>&1 &
sleep 3; K=$(cat $D/api_key); curl -s -X POST -H "X-API-Key: $K" -d '{}' localhost:18766/arm >/dev/null
# wait until vdo_end done, then break auth
until grep -q "FIRE vdo_end" /tmp/rr_sim2.out; do sleep 1; done
python3 - <<PY
import json;p='$D/sim_world.json';w=json.load(open(p));w['auth_ok']=False;json.dump(w,open(p,'w'))
PY
echo "$(date +%T) auth broken (401)"; sleep 30
python3 - <<PY
import json;p='$D/sim_world.json';w=json.load(open(p));w['auth_ok']=True;json.dump(w,open(p,'w'))
PY
echo "$(date +%T) auth restored"; sleep 25
pkill -f "rr_sim2 --sim run"
grep -E "FIRE|AUTH|WARN|OFF|StopStream|DONE|LOADED" /tmp/rr_sim2.out
grep -c StopStream $D/sim_calls.jsonl
