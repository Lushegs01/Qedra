// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

import {Test} from "forge-std/Test.sol";
import {MiniProxy, CounterV1, CounterV2} from "../../src/S3_UpgradeableProxy.sol";

contract H3 is Test {
    address constant ADMIN = address(0xAD);
    address constant OWNER = address(0x0E);

    function _deploy() internal returns (MiniProxy p) {
        p = new MiniProxy(address(new CounterV1()), ADMIN);
        CounterV1(address(p)).initialize(OWNER);
    }

    /// Expected PASS: nobody but the admin can upgrade.
    function check_only_admin_upgrades(address caller, address impl) public {
        vm.assume(caller != ADMIN);
        MiniProxy p = _deploy();
        vm.prank(caller);
        (bool ok,) = address(p).call(abi.encodeWithSelector(MiniProxy.upgradeTo.selector, impl));
        assertFalse(ok);
    }

    /// Expected counterexample: the owner survives an upgrade (it does not, storage collision).
    function check_owner_survives_upgrade(uint8 increments) public {
        MiniProxy p = _deploy();
        for (uint256 i = 0; i < increments; ++i) {
            vm.prank(OWNER);
            CounterV1(address(p)).increment();
        }
        CounterV2 v2 = new CounterV2();
        vm.prank(ADMIN);
        p.upgradeTo(address(v2));
        assertEq(CounterV2(address(p)).owner(), OWNER);
    }

    /// Delegatecall into a SYMBOLIC implementation address (unknown code). How does halmos report this?
    function check_delegate_to_symbolic_impl(address impl) public {
        MiniProxy p = _deploy();
        vm.prank(ADMIN);
        p.upgradeTo(impl);
        vm.prank(OWNER);
        (bool ok,) = address(p).call(abi.encodeWithSignature("increment()"));
        assertTrue(ok || !ok);
        assertEq(CounterV1(address(p)).owner(), OWNER); // a malicious impl could change anything
    }
}
