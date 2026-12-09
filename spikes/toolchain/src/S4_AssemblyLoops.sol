// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

/// Sample 4: inline assembly and loops.
/// * Balances live at hand-computed storage slots written in assembly (opaque to source-level analyses).
/// * KNOWN BUG (deliberate): `distribute` credits the recipient at index 5 twice. Any check that unrolls the loop
///   fewer than 6 times cannot see it; this is the canonical "bounded PROVEN" trap.
contract AssemblyLoops {
    uint256 public totalCredited;

    function balanceOf(address who) public view returns (uint256 b) {
        assembly {
            mstore(0x00, who)
            mstore(0x20, 0x5145445241) // "QEDRA" domain tag
            b := sload(keccak256(0x00, 0x40))
        }
    }

    function _credit(address who, uint256 amount) internal {
        assembly {
            mstore(0x00, who)
            mstore(0x20, 0x5145445241)
            let slot := keccak256(0x00, 0x40)
            sstore(slot, add(sload(slot), amount))
        }
    }

    /// Credits `amountEach` to every recipient. Total credited must equal amountEach * recipients.length.
    function distribute(address[] calldata recipients, uint256 amountEach) external {
        uint256 n = recipients.length;
        for (uint256 i = 0; i < n; ++i) {
            _credit(recipients[i], amountEach);
            totalCredited += amountEach;
            if (i == 5) {
                _credit(recipients[i], amountEach); // BUG: double credit, not counted in totalCredited
            }
        }
    }

    /// Pure arithmetic in assembly: sum of a calldata array with an explicit overflow check.
    function sum(uint256[] calldata xs) external pure returns (uint256 s) {
        assembly {
            let len := xs.length
            let ptr := xs.offset
            for { let i := 0 } lt(i, len) { i := add(i, 1) } {
                let v := calldataload(add(ptr, mul(i, 0x20)))
                let t := add(s, v)
                if lt(t, s) { revert(0, 0) }
                s := t
            }
        }
    }
}
