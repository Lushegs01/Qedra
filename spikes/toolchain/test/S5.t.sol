// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {OverloadVault} from "../src/S5_InheritanceOverloads.sol";

contract S5Test is Test {
    OverloadVault v;
    address user = address(0x05E2);

    function setUp() public {
        v = new OverloadVault();
        vm.deal(user, 10 ether);
        vm.prank(user);
        v.deposit{value: 10 ether}();
    }

    /// C3 linearization: Base.feeBps -> super = Fees (20) + 5.
    function test_linearization_fee() public view {
        assertEq(v.feeBps(), 25);
    }

    function test_pause_blocks_single_arg_overload() public {
        v.setPaused(true);
        vm.prank(user);
        vm.expectRevert(bytes("paused"));
        v.withdraw(1 ether);
    }

    /// The two-argument overload ignores the pause. Overloads must be addressed by full signature.
    function test_QEDRA_paused_bypass_via_overload() public {
        v.setPaused(true);
        vm.prank(user);
        v.withdraw(1 ether, user);
        assertEq(v.balanceOf(user), 9 ether);
        assertEq(user.balance, 1 ether - (1 ether * 25) / 10_000);
    }

    /// Generic property "when paused, no withdrawal succeeds", over both overloads via raw selectors.
    function testFuzz_paused_means_no_withdrawal(uint256 amt, bool twoArg) public {
        amt = bound(amt, 1, 10 ether);
        v.setPaused(true);
        bytes memory data = twoArg
            ? abi.encodeWithSignature("withdraw(uint256,address)", amt, user)
            : abi.encodeWithSignature("withdraw(uint256)", amt);
        vm.prank(user);
        (bool ok,) = address(v).call(data);
        assertFalse(ok, "withdrawal succeeded while paused");
    }
}
