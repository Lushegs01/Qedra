#!/usr/bin/env bash
# Film capture: run the real QEDRA stack locally (mock bank, Guard gateway, REST API, dashboard) and drive the
# shipped payout-agent scenario through it, so the dashboard shows genuine decisions.
#   film/capture/stack.sh <workdir>
# Ports: bank 8788, Guard 8787, API 8790, dashboard 3000. Tokens below are throwaway local demo values.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
W="$1"; mkdir -p "$W"
export QEDRA_AGENT_TOKEN=agent-token-film-0000000001
export QEDRA_LEAD_TOKEN=lead-token-film-00000000001
export QEDRA_API_TOKEN=api-token-film-000000000001
export PATH="$HOME/.foundry/bin:$PATH"
cd "$REPO"

python3 - "$W" "$REPO" <<'PY'
import json, sys, pathlib
w, repo = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
ex = repo / "examples/payout-agent"
cfg = json.loads((ex / "guard.json").read_text())
cfg |= {"database": f"sqlite:///{w}/guard.db", "tools": str(ex / "tools.json"), "overlay": str(ex / "overlay.json"),
        "policies": [str(ex / "fixed.plx")]}
(w / "guard.json").write_text(json.dumps(cfg))
s = json.loads((ex / "scenario.json").read_text())
(w / "scenario.json").write_text(json.dumps(s))
pw = (w / "pw.txt").read_text().strip()
(w / "users.json").write_text(json.dumps({"users": [{"id": "tunde", "name": "Tunde (finance lead)",
    "roles": ["viewer", "approver", "auditor", "policy_editor", "scanner"], "password": pw,
    "guard_token_env": "QEDRA_LEAD_TOKEN"}]}))
PY

nohup uv run qedra mock-bank serve --port 8788 --balance NGN=100000000 \
  --beneficiary "0123456789=account 0123456789" --beneficiary "0222222222=account 0222222222" \
  --beneficiary "9988776655=account 9988776655" > "$W/bank.log" 2>&1 &
nohup uv run qedra guard serve -c "$W/guard.json" --port 8787 > "$W/guard.log" 2>&1 &
nohup uv run qedra api serve --root . --database "$W/api.db" --port 8790 > "$W/api.log" 2>&1 &
( cd dashboard && QEDRA_DASHBOARD_USERS_FILE="$W/users.json" QEDRA_DASHBOARD_SECRET=film-demo-secret-0123456789abcdef0123456789 \
  QEDRA_API_URL=http://127.0.0.1:8790 QEDRA_GUARD_URL=http://127.0.0.1:8787 nohup npm start > "$W/dash.log" 2>&1 & )

for u in http://127.0.0.1:8788/ledger http://127.0.0.1:8787/v1/health http://127.0.0.1:3000/login; do
  for i in $(seq 1 120); do curl -s -o /dev/null "$u" && break; sleep 0.5; done
done
echo "stack up"
