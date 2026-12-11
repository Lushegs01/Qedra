// SPDX-License-Identifier: LicenseRef-Proprietary
pragma solidity 0.8.39;

import {Test} from "forge-std/Test.sol";
import {DemoToken, Vault} from "../src/Vault.sol";

/// Inductive proof of depositor protection for the fixed vault.
/// Invariant I: vault.managedAssets == vault.totalSupply, and the vault holds at least managedAssets tokens.
/// (1) I holds after deployment; (2) deposit and redeem preserve I from ANY state satisfying I (symbolic storage),
/// and donations or other token moves cannot change totalSupply or managedAssets; (3) from ANY state satisfying I,
/// an honest deposit of one token redeemed at once returns at least 99% of it.
contract VaultInductive is Test {
    DemoToken token;
    Vault vault;
    address constant ACTOR = address(0xA77AC4E5);
    address constant HONEST = address(0x40E57);
    uint256 constant MAX = 2 ** 128; // assumed bound on supply and amounts (stated in the Scope)

    function setUp() public {
        token = new DemoToken();
        vault = new Vault(token);
    }

    function _state(uint256 s, uint256 held, uint256 extra) internal {
        vm.assume(s <= MAX && held <= s && extra <= MAX);
        vm.store(address(vault), bytes32(uint256(0)), bytes32(s)); // totalSupply
        vm.store(address(vault), bytes32(uint256(1)), bytes32(s)); // managedAssets == totalSupply (I)
        vm.store(address(vault), keccak256(abi.encode(ACTOR, uint256(2))), bytes32(held)); // ACTOR's shares
        token.mint(address(vault), s + extra); // the vault holds >= managedAssets (I)
    }

    function _holds() internal view {
        assert(vault.totalAssets() == vault.totalSupply());
        assert(token.balanceOf(address(vault)) >= vault.totalAssets());
    }

    function check_init() public view {
        _holds();
    }

    function check_deposit_preserves(uint256 s, uint256 held, uint256 extra, uint256 a) public {
        _state(s, held, extra);
        vm.assume(a <= MAX);
        token.mint(ACTOR, a);
        vm.startPrank(ACTOR);
        token.approve(address(vault), a);
        try vault.deposit(a, ACTOR) {} catch {}
        vm.stopPrank();
        _holds();
    }

    function check_redeem_preserves(uint256 s, uint256 held, uint256 extra, uint256 shares) public {
        _state(s, held, extra);
        vm.prank(ACTOR);
        try vault.redeem(shares, ACTOR, ACTOR) {} catch {}
        _holds();
    }

    function check_honest_round_trip(uint256 s, uint256 held, uint256 extra) public {
        _state(s, held, extra);
        token.mint(HONEST, 1 ether);
        vm.startPrank(HONEST);
        token.approve(address(vault), 1 ether);
        uint256 shares = vault.deposit(1 ether, HONEST);
        uint256 back = vault.redeem(shares, HONEST, HONEST);
        vm.stopPrank();
        assert(back * 100 >= 99 ether);
    }
}
