// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {OverloadVault} from "../../src/S5_InheritanceOverloads.sol";

contract H5 is Test {
    address constant USER = address(0x05E2);

    /// Expected counterexample via the second overload.
    function check_paused_blocks_all_withdrawals(uint256 amt, bool twoArg) public {
        OverloadVault v = new OverloadVault();
        vm.deal(USER, 10 ether);
        vm.prank(USER);
        v.deposit{value: 10 ether}();
        v.setPaused(true);
        bytes memory data = twoArg
            ? abi.encodeWithSignature("withdraw(uint256,address)", amt, USER)
            : abi.encodeWithSignature("withdraw(uint256)", amt);
        vm.prank(USER);
        (bool ok,) = address(v).call(data);
        assertFalse(ok);
    }

    function check_fee_linearization() public {
        assertEq(new OverloadVault().feeBps(), 25);
    }
}
