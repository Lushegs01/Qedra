"""Minimal Ethereum JSON-RPC client for the fork node (spec 7.2). Standard library only, no LLM, no retries.

Every failure is an ``RpcError``: the callers turn it into a fail-closed decision, never into a guess.
"""

from __future__ import annotations

import itertools
import json
import time
import urllib.error
import urllib.request
from typing import Any


class RpcError(RuntimeError):
    """The node could not be reached, answered with an error, or answered with something that is not JSON-RPC."""

    def __init__(self, message: str, code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class JsonRpc:
    def __init__(self, url: str, timeout_s: float = 30.0) -> None:
        if not url.startswith(("http://", "https://")):
            raise ValueError("the RPC URL must be http(s)")
        self.url = url
        self.timeout_s = timeout_s
        self._ids = itertools.count(1)
        # Never through an environment proxy: the fork node is local, and a proxy must not see transactions.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method: str, *params: Any) -> Any:
        body = json.dumps({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": list(params)})
        req = urllib.request.Request(  # noqa: S310 (http(s) only: the scheme is checked in __init__)
            self.url, data=body.encode(), headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with self._opener.open(req, timeout=self.timeout_s) as resp:
                raw = resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise RpcError(f"{method}: node unreachable ({type(e).__name__})") from e
        try:
            msg = json.loads(raw)
        except ValueError as e:
            raise RpcError(f"{method}: the node did not answer JSON") from e
        if not isinstance(msg, dict):
            raise RpcError(f"{method}: malformed JSON-RPC answer")
        if msg.get("error") is not None:
            err = msg["error"] if isinstance(msg["error"], dict) else {"message": str(msg["error"])}
            code = err.get("code")
            raise RpcError(f"{method}: {err.get('message', 'error')}", code if isinstance(code, int) else None,
                           err.get("data"))  # fmt: skip
        if "result" not in msg:
            raise RpcError(f"{method}: no result in the answer")
        return msg["result"]

    # ---- typed helpers ---------------------------------------------------------------------------------------------

    def block_number(self) -> int:
        return hex_int(self.call("eth_blockNumber"))

    def block(self, number: int) -> dict[str, Any]:
        b = self.call("eth_getBlockByNumber", hex(number), False)
        if not isinstance(b, dict):
            raise RpcError(f"block {number} not found")
        return b

    def chain_id(self) -> int:
        return hex_int(self.call("eth_chainId"))

    def nonce(self, address: str, block: str = "latest") -> int:
        return hex_int(self.call("eth_getTransactionCount", address, block))

    def eth_balance(self, address: str, block: str = "latest") -> int:
        return hex_int(self.call("eth_getBalance", address, block))

    def wait_receipt(self, tx_hash: str, timeout_s: float = 30.0) -> dict[str, Any]:
        """Poll until the transaction is mined (anvil's automine answers before the block is sealed)."""
        deadline = time.monotonic() + timeout_s
        while True:
            r = self.call("eth_getTransactionReceipt", tx_hash)
            if isinstance(r, dict):
                return r
            if time.monotonic() > deadline:
                raise RpcError(f"transaction {tx_hash[:12]}… not mined within {timeout_s:.0f} s")
            time.sleep(0.02)

    def eth_call(self, to: str, data: str, block: str = "latest") -> str:
        out = self.call("eth_call", {"to": to, "data": data}, block)
        if not isinstance(out, str):
            raise RpcError("eth_call: non-hex result")
        return out


def hex_int(v: Any) -> int:
    if not isinstance(v, str) or not v.startswith("0x"):
        raise RpcError(f"expected a hex quantity, got {type(v).__name__}")
    return int(v, 16)
