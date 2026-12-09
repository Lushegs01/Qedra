// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {BareERC20} from "../src/S1_BareERC20.sol";

contract S1Handler is Test {
    BareERC20 public token;
    address[] public actors;

    constructor(BareERC20 t) {
        token = t;
        for (uint256 i = 0; i < 4; ++i) actors.push(address(uint160(0x1000 + i)));
    }

    function actorCount() external view returns (uint256) {
        return actors.length;
    }

    function mint(uint256 who, uint256 amt) external {
        amt = bound(amt, 0, 1e30);
        token.mint(actors[who % actors.length], amt);
    }

    function transfer(uint256 from, uint256 to, uint256 amt) external {
        address f = actors[from % actors.length];
        amt = bound(amt, 0, token.balanceOf(f));
        vm.prank(f);
        token.transfer(actors[to % actors.length], amt);
    }

    function approveAndTransferFrom(uint256 from, uint256 spender, uint256 to, uint256 amt) external {
        address f = actors[from % actors.length];
        address s = actors[spender % actors.length];
        amt = bound(amt, 0, token.balanceOf(f));
        vm.prank(f);
        token.approve(s, amt);
        vm.prank(s);
        token.transferFrom(f, actors[to % actors.length], amt);
    }
}

contract S1Test is Test {
    BareERC20 token;
    S1Handler handler;

    function setUp() public {
        handler = new S1Handler(new BareERC20("T", "T", 18));
        token = handler.token();
        targetContract(address(handler));
    }

    /// Supply conservation. The handler (owner of token) is the only minter.
    function invariant_supply_equals_sum_of_balances() public view {
        uint256 s;
        for (uint256 i = 0; i < handler.actorCount(); ++i) s += token.balanceOf(handler.actors(i));
        assertEq(s, token.totalSupply());
    }

    function testFuzz_transfer_conserves(uint256 a, uint256 b) public {
        BareERC20 t = new BareERC20("T", "T", 18);
        a = bound(a, 0, 1e30);
        t.mint(address(this), a);
        b = bound(b, 0, a);
        t.transfer(address(0xBEEF), b);
        assertEq(t.balanceOf(address(this)) + t.balanceOf(address(0xBEEF)), a);
    }
}
