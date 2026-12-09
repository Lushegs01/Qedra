#!/usr/bin/env bash
# Fork-drift experiment, fully offline: anvil "upstream" plays the live chain; a second anvil forks it.
# Shows (1) a fork pinned at block N is stable while upstream moves on, (2) an unpinned fork silently drifts.
set -euo pipefail
FOUNDRY=${FOUNDRY_BIN:-/opt/foundry/bin}
UP=8545; PINNED=8546; LATEST=8547
KEY=0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80   # anvil default dev key #0 (public)
ME=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266
cleanup() { kill $(jobs -p) 2>/dev/null || true; }
trap cleanup EXIT
# Wait until an anvil answers RPC (a fixed sleep raced under load; see PROGRESS session 3).
ready() { for _ in $(seq 1 200); do "$FOUNDRY/cast" block-number --rpc-url "http://127.0.0.1:$1" >/dev/null 2>&1 && return 0; sleep 0.1; done
          echo "anvil on port $1 did not start" >&2; return 1; }
"$FOUNDRY/anvil" --port $UP --silent --chain-id 31337 & ready $UP
TOKEN=$("$FOUNDRY/forge" create src/S1_BareERC20.sol:BareERC20 --rpc-url http://127.0.0.1:$UP --private-key $KEY \
        --broadcast --constructor-args T T 18 2>/dev/null | awk '/Deployed to/{print $3}')
"$FOUNDRY/cast" send -q $TOKEN "mint(address,uint256)" $ME 100 --rpc-url http://127.0.0.1:$UP --private-key $KEY
N=$("$FOUNDRY/cast" block-number --rpc-url http://127.0.0.1:$UP)
echo "token=$TOKEN pinned_block=$N balance_at_N=$("$FOUNDRY/cast" call $TOKEN 'balanceOf(address)(uint256)' $ME --rpc-url http://127.0.0.1:$UP)"
"$FOUNDRY/anvil" --port $PINNED --silent --fork-url http://127.0.0.1:$UP --fork-block-number $N & ready $PINNED
# upstream moves on after the pin
"$FOUNDRY/cast" send -q $TOKEN "mint(address,uint256)" $ME 900 --rpc-url http://127.0.0.1:$UP --private-key $KEY
"$FOUNDRY/anvil" --port $LATEST --silent --fork-url http://127.0.0.1:$UP & ready $LATEST
q() { "$FOUNDRY/cast" call $TOKEN 'balanceOf(address)(uint256)' $ME --rpc-url http://127.0.0.1:$1; }
echo "upstream_now=$(q $UP) pinned_fork=$(q $PINNED) unpinned_fork=$(q $LATEST)"
echo "pinned_fork_block=$("$FOUNDRY/cast" block-number --rpc-url http://127.0.0.1:$PINNED) unpinned_fork_block=$("$FOUNDRY/cast" block-number --rpc-url http://127.0.0.1:$LATEST)"
