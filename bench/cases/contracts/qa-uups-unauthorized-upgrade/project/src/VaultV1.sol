// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// UUPS-style implementation: the implementation itself performs upgrades.
contract VaultV1 {
    bytes32 internal constant IMPLEMENTATION_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;
    address public owner;
    bool public initialized;

    function initialize(address owner_) external {
        require(!initialized, "already initialized");
        initialized = true;
        owner = owner_;
    }

    function deposit() external payable {}

    function upgradeTo(address newImplementation) external {
        assembly {
            sstore(IMPLEMENTATION_SLOT, newImplementation)
        }
    }

    function withdrawAll(address payable to) external {
        require(msg.sender == owner, "not owner");
        to.transfer(address(this).balance);
    }
}
