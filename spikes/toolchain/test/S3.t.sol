// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {MiniProxy, CounterV1, CounterV2} from "../src/S3_UpgradeableProxy.sol";

contract S3Test is Test {
    address admin = address(0xAD);
    address owner = address(0x0E);

    function _deploy() internal returns (MiniProxy p) {
        p = new MiniProxy(address(new CounterV1()), admin);
        CounterV1(address(p)).initialize(owner);
    }

    function test_delegatecall_roundtrip() public {
        MiniProxy p = _deploy();
        vm.prank(owner);
        CounterV1(address(p)).increment();
        assertEq(CounterV1(address(p)).count(), 1);
        assertEq(CounterV1(address(p)).owner(), owner);
    }

    function test_only_admin_upgrades() public {
        MiniProxy p = _deploy();
        CounterV2 v2 = new CounterV2();
        vm.expectRevert(bytes("not admin"));
        p.upgradeTo(address(v2));
    }

    /// Storage-layout collision on upgrade: after V1 -> V2 the owner check reads V1's `count` slot.
    function test_QEDRA_upgrade_storage_collision() public {
        MiniProxy p = _deploy();
        vm.prank(owner);
        CounterV1(address(p)).increment(); // count = 1
        CounterV2 v2 = new CounterV2(); // NOT inline: vm.prank would be consumed by the `new` call
        vm.prank(admin);
        p.upgradeTo(address(v2));
        assertEq(CounterV2(address(p)).owner(), address(1), "owner now reads old count slot");
        vm.prank(owner);
        vm.expectRevert(bytes("not owner"));
        CounterV2(address(p)).increment(); // the real owner is locked out
        vm.prank(address(1));
        CounterV2(address(p)).increment(); // address(1) is now "owner"
    }

    /// The bare implementation contract is never initialized: anyone can claim it.
    function test_QEDRA_implementation_uninitialized() public {
        CounterV1 impl = new CounterV1();
        vm.prank(address(0xBAD));
        impl.initialize(address(0xBAD));
        assertEq(impl.owner(), address(0xBAD));
    }
}
