#!/usr/bin/env bash
# M9 gate: everything from a clean clone, following README.md's quickstart.
# Usage: scripts/clean-clone-gate.sh [work-dir]   (needs uv, Docker, Node 22, and anvil on PATH)
# Behind a TLS-intercepting proxy set QEDRA_EXTRA_CA=<ca bundle> for the image build.
set -u
G="$(cd "${1:-$(mktemp -d)}" && pwd)"
cd $G
step() { echo; echo "===== $1 ($(date -u +%H:%M:%S))"; }
step "clone"; git clone -q https://github.com/Lushegs01/Qedra.git qedra && cd qedra && git log --oneline -1
step "uv sync"; uv sync 2>&1 | tail -2; echo "exit=$?"
step "docker build"; docker build -q -f docker/analyser.Dockerfile ${QEDRA_EXTRA_CA:+--secret id=extra_ca,src=$QEDRA_EXTRA_CA} -t qedra-analyser:dev . 2>&1 | tail -2; echo "exit=${PIPESTATUS[0]}"
step "gateway build"; (cd gateway && npm ci --silent && npm run -s build) 2>&1 | tail -3; echo "exit=$?"
step "demo 1: vault-exploit"; t=$SECONDS; uv run python examples/vault-exploit/demo.py > $G/vault.log 2>&1; echo "exit=$? in $((SECONDS-t))s"; tail -15 $G/vault.log
step "demo 2: payout-agent"; t=$SECONDS; uv run python examples/payout-agent/demo.py > $G/payout.log 2>&1; echo "exit=$? in $((SECONDS-t))s"; tail -15 $G/payout.log
step "demo 3: treasury-agent"; t=$SECONDS; uv run python examples/treasury-agent/demo.py > $G/treasury.log 2>&1; echo "exit=$? in $((SECONDS-t))s"; tail -15 $G/treasury.log
step "dashboard build"; (cd dashboard && npm ci --silent && NEXT_TELEMETRY_DISABLED=1 npm run -s build && npm test 2>&1 | grep -E '^# (pass|fail)') 2>&1 | tail -6; echo "exit=$?"
step "done"
