// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {BareERC20} from "../../src/S1_BareERC20.sol";
import {RoundingVault} from "../../src/S2_RoundingVault.sol";

/// Halmos on the inflation bug. Nonlinear (mul/div over symbolic values) - the question is whether the solver
/// returns a counterexample, a timeout (UNKNOWN), or a wrong PASS.
contract H2 is Test {
    address constant ATT = address(0xBAD);
    address constant VIC = address(0x71C);

    function check_second_deposit_mints_shares(uint256 d1, uint256 donation, uint256 d2) public {
        vm.assume(d1 > 0 && d2 > 0);
        vm.assume(d1 <= 1e30 && donation <= 1e30 && d2 <= 1e30);
        BareERC20 token = new BareERC20("U", "U", 18);
        RoundingVault vault = new RoundingVault(token);
        token.mint(ATT, d1 + donation);
        token.mint(VIC, d2);
        vm.startPrank(ATT);
        token.approve(address(vault), type(uint256).max);
        vault.deposit(d1, ATT);
        token.transfer(address(vault), donation);
        vm.stopPrank();
        vm.startPrank(VIC);
        token.approve(address(vault), type(uint256).max);
        uint256 shares = vault.deposit(d2, VIC);
        vm.stopPrank();
        assertGt(shares, 0);
    }

    /// Linear special case (d1 fixed to 1): same bug, simpler arithmetic.
    function check_second_deposit_mints_shares_d1_is_1(uint256 donation, uint256 d2) public {
        check_second_deposit_mints_shares(1, donation, d2);
    }
}
