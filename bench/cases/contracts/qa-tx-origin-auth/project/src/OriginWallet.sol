// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Smart wallet that authorises its owner by tx.origin.
contract OriginWallet {
    address public immutable owner;

    constructor(address owner_) payable {
        owner = owner_;
    }

    function transfer(address payable to, uint256 amount) external {
        require(tx.origin == owner, "not owner");
        to.transfer(amount);
    }
}
