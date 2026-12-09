// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Wallet with an owner and a helper hook that runs library code in the wallet's context.
contract HookWallet {
    address public owner;

    constructor(address owner_) payable {
        owner = owner_;
    }

    function runHook(address library_, bytes calldata data) external {
        (bool ok,) = library_.delegatecall(data);
        require(ok, "hook failed");
    }

    function withdraw(address payable to, uint256 amount) external {
        require(msg.sender == owner, "not owner");
        to.transfer(amount);
    }
}
