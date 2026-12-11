// SPDX-License-Identifier: LicenseRef-Proprietary
// The deployment QEDRA scans in CI (setUp only).
pragma solidity 0.8.39;

import {Test} from "forge-std/Test.sol";
import {DemoToken, Vault} from "../src/Vault.sol";

contract VaultFixture is Test {
    DemoToken token;
    Vault vault;
    address alice = makeAddr("alice"); // an honest user who holds tokens and will deposit later

    function setUp() public {
        token = new DemoToken();
        vault = new Vault(token);
        token.mint(alice, 1_000 ether);
    }
}
