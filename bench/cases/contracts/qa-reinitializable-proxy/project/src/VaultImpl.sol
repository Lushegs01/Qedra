// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Implementation of an Ether vault behind a proxy.
contract VaultImpl {
    address public owner;

    function initialize(address owner_) external {
        owner = owner_;
    }

    function deposit() external payable {}

    function withdrawAll(address payable to) external {
        require(msg.sender == owner, "not owner");
        to.transfer(address(this).balance);
    }
}
