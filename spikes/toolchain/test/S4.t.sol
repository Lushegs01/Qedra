// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {AssemblyLoops} from "../src/S4_AssemblyLoops.sol";

contract S4Test is Test {
    function _recipients(uint256 n) internal pure returns (address[] memory r) {
        r = new address[](n);
        for (uint256 i = 0; i < n; ++i) r[i] = address(uint160(0x1000 + i));
    }

    /// Conservation: what was credited equals totalCredited. Fuzzing over the batch size finds n >= 6.
    function testFuzz_distribute_conserves(uint8 n, uint96 each) public {
        n = uint8(bound(n, 0, 12));
        AssemblyLoops c = new AssemblyLoops();
        address[] memory r = _recipients(n);
        c.distribute(r, each);
        uint256 s;
        for (uint256 i = 0; i < n; ++i) s += c.balanceOf(r[i]);
        assertEq(s, c.totalCredited());
    }

    /// Same property with batches capped at 5 (a "loop bound" of 5): passes, and says nothing about n >= 6.
    function testFuzz_distribute_conserves_upto5(uint8 n, uint96 each) public {
        n = uint8(bound(n, 0, 5));
        AssemblyLoops c = new AssemblyLoops();
        address[] memory r = _recipients(n);
        c.distribute(r, each);
        uint256 s;
        for (uint256 i = 0; i < n; ++i) s += c.balanceOf(r[i]);
        assertEq(s, c.totalCredited());
    }

    function testFuzz_sum_matches(uint64[] memory xs) public {
        uint256[] memory ys = new uint256[](xs.length);
        uint256 expect;
        for (uint256 i = 0; i < xs.length; ++i) {
            ys[i] = xs[i];
            expect += xs[i];
        }
        assertEq(new AssemblyLoops().sum(ys), expect);
    }
}
