// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";

/// H-12: under Halmos, makeAddr/vm.addr return an unconstrained symbolic address, not the concrete keccak-derived
/// one Foundry computes. Expected: COUNTEREXAMPLE (the solver picks 0x1234).
contract H6 is Test {
    address internal a;

    function setUp() public {
        a = makeAddr("qedra-h6");
    }

    function check_makeaddr_is_not_concrete() public view {
        assert(a != address(0x1234));
    }
}

/// H-13: setUp must be single-path. Branching on a symbolic address in setUp makes Halmos stop before any check.
/// Expected: an error, never a PASS of the trivially true check below.
contract H7 is Test {
    address internal a;

    function setUp() public {
        a = makeAddr("qedra-h7");
        if (a == address(0x1234)) a = address(1);
    }

    function check_trivially_true() public pure {
        assert(true);
    }
}
