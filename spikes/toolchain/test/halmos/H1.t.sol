// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {BareERC20} from "../../src/S1_BareERC20.sol";

/// Halmos: symbolic inputs are the function parameters. Expected: PASS on all paths (S1 is correct).
contract H1 is Test {
    function check_transfer_conserves(address a, address b, uint256 x, uint256 y, uint256 amt) public {
        vm.assume(a != b && a != address(0) && b != address(0));
        BareERC20 t = new BareERC20("T", "T", 18);
        t.mint(a, x);
        t.mint(b, y); // reverts on overflow: that path is not a counterexample
        vm.prank(a);
        t.transfer(b, amt);
        assertEq(t.balanceOf(a) + t.balanceOf(b), x + y);
        assertEq(t.totalSupply(), x + y);
    }

    function check_transferFrom_respects_allowance(address o, address s, uint256 bal, uint256 allow, uint256 amt)
        public
    {
        vm.assume(o != s && o != address(0) && s != address(0));
        BareERC20 t = new BareERC20("T", "T", 18);
        t.mint(o, bal);
        vm.prank(o);
        t.approve(s, allow);
        vm.prank(s);
        t.transferFrom(o, s, amt);
        assertLe(amt, allow); // if the call did not revert, amt was within the allowance
    }
}
