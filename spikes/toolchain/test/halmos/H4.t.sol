// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {AssemblyLoops} from "../../src/S4_AssemblyLoops.sol";

/// THE bound trap. The bug needs >= 6 iterations. Run with default --loop 2 and again with --loop 8.
contract H4 is Test {
    function check_distribute_conserves(uint8 n, uint96 each) public {
        vm.assume(n <= 8);
        address[] memory r = new address[](n);
        for (uint256 i = 0; i < n; ++i) r[i] = address(uint160(0x1000 + i));
        AssemblyLoops c = new AssemblyLoops();
        c.distribute(r, each);
        uint256 s;
        for (uint256 i = 0; i < n; ++i) s += c.balanceOf(r[i]);
        assertEq(s, c.totalCredited());
    }

    /// Same property with a symbolic dynamic array: governed by --array-lengths / --default-array-lengths (0,1,2).
    function check_distribute_conserves_symarray(address[] calldata r, uint96 each) public {
        for (uint256 i = 0; i < r.length; ++i) {
            for (uint256 j = 0; j < i; ++j) vm.assume(r[i] != r[j]);
        }
        AssemblyLoops c = new AssemblyLoops();
        c.distribute(r, each);
        uint256 s;
        for (uint256 i = 0; i < r.length; ++i) s += c.balanceOf(r[i]);
        assertEq(s, c.totalCredited());
    }

    function check_sum_no_silent_overflow(uint256 a, uint256 b) public {
        uint256[] memory xs = new uint256[](2);
        xs[0] = a;
        xs[1] = b;
        try new AssemblyLoops().sum(xs) returns (uint256 s) {
            assertEq(s, a + b); // would revert in checked math if a+b overflowed -> that path fails the assert
        } catch {
            assertTrue(a > type(uint256).max - b); // reverted only on real overflow
        }
    }
}
