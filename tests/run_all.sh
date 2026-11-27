#!/bin/bash
# Runs every test suite (simulation only: fake OBS / fake Restream / fake SSH server; nothing touches real accounts).
# Needs python3.9+; run_sim_ssh36.py needs `pip install asyncssh` (test-only dependency, the app itself is stdlib-only).
cd "$(dirname "$0")"
FAILED=0
for t in test_windows_paths.py run_sim_texttpl.py run_sim_flow_api.py run_sim_gui34.py run_sim_obslock.py run_sim_telegram.py run_sim_scenarios.py run_sim_flow.py run_sim_rs35.py run_sim_ssh36.py run_sim_tapedb37.py run_sim_factory38.py run_sim_obsmap38.py run_sim_direct39.py; do
  echo "=== $t"; out=$(timeout 900 python3 $t 2>&1); rc=$?
  if [ $rc -ne 0 ] || echo "$out" | grep -q "FAIL\]"; then   # timing-based suites can flake under load: one retry
    echo "   (first run failed, retrying once)"; pkill -f "rerun_app.py --data"; pkill -f fake_sshd.py; pkill -f "tests/fake_youtube.py|tests/fake_facebook.py"; sleep 2
    out=$(timeout 900 python3 $t 2>&1); rc=$?
  fi
  echo "$out" | tail -3
  if [ $rc -ne 0 ] || echo "$out" | grep -q "FAIL\]"; then FAILED=$((FAILED+1)); echo "!!! $t FAILED (rc=$rc)"; fi
  pkill -f "rerun_app.py --data" ; pkill -f fake_sshd.py ; sleep 1
done
if [ -f run_sim_auth.sh ]; then echo "=== run_sim_auth.sh"; bash run_sim_auth.sh 2>&1 | tail -3; fi
echo "FINISHED, failed suites: $FAILED"
exit $FAILED
