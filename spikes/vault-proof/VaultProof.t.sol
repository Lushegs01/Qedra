// SPDX-License-Identifier: LicenseRef-Proprietary
pragma solidity 0.8.39;

import {Test} from "forge-std/Test.sol";
import {DemoToken, Vault} from "../src/Vault.sol";

/// Depositor protection, checked symbolically: after up to two arbitrary attacker moves (deposit, redeem or a
/// direct donation, with symbolic amounts), an honest deposit of one whole token redeemed at once returns >= 99%.
contract VaultProof is Test {
    DemoToken token;
    Vault vault;
    address constant ATTACKER = address(0xA77AC4E5);
    address constant HONEST = address(0x40E57);

    function setUp() public {
        token = new DemoToken();
        vault = new Vault(token);
        token.mint(ATTACKER, 1_000_000 ether);
        token.mint(HONEST, 1 ether);
    }

    function _move(uint8 kind, uint256 amount) internal {
        vm.startPrank(ATTACKER);
        if (kind % 3 == 0) {
            token.approve(address(vault), amount);
            try vault.deposit(amount, ATTACKER) {} catch {}
        } else if (kind % 3 == 1) {
            try vault.redeem(amount, ATTACKER, ATTACKER) {} catch {}
        } else {
            try token.transfer(address(vault), amount) {} catch {}
        }
        vm.stopPrank();
    }

    function check_depositor_protection(uint8 k1, uint256 a1, uint8 k2, uint256 a2) public {
        _move(k1, a1);
        _move(k2, a2);
        vm.startPrank(HONEST);
        token.approve(address(vault), 1 ether);
        uint256 shares = vault.deposit(1 ether, HONEST);
        uint256 back = vault.redeem(shares, HONEST, HONEST);
        vm.stopPrank();
        assert(back * 100 >= 99 ether);
    }
}
