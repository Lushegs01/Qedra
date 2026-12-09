// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

/// Sample 5: diamond multiple inheritance (C3 linearization, super chains) and overloaded functions.
/// KNOWN BUG (deliberate): the pause check is applied in withdraw(uint256) but not in the overload
/// withdraw(uint256,address), so a paused vault can still be drained through the second overload.
abstract contract Owned {
    address public owner = msg.sender;

    modifier onlyOwner() {
        require(msg.sender == owner, "not owner");
        _;
    }
}

abstract contract Pausable is Owned {
    bool public paused;

    function setPaused(bool p) external onlyOwner {
        paused = p;
    }

    function feeBps() public view virtual returns (uint256) {
        return 10;
    }
}

abstract contract Fees is Owned {
    function feeBps() public view virtual returns (uint256) {
        return 20;
    }
}

abstract contract Base is Pausable, Fees {
    // C3 linearization: Base, Fees, Pausable, Owned -> super.feeBps() resolves to Fees (20)
    function feeBps() public view virtual override(Pausable, Fees) returns (uint256) {
        return super.feeBps() + 5;
    }
}

contract OverloadVault is Base {
    mapping(address => uint256) public balanceOf;

    function deposit() external payable {
        balanceOf[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) external {
        require(!paused, "paused");
        _withdraw(amount, msg.sender);
    }

    function withdraw(uint256 amount, address to) external {
        _withdraw(amount, to); // BUG: missing pause check
    }

    function _withdraw(uint256 amount, address to) internal {
        require(balanceOf[msg.sender] >= amount, "balance");
        balanceOf[msg.sender] -= amount;
        uint256 fee = (amount * feeBps()) / 10_000;
        (bool ok,) = to.call{value: amount - fee}("");
        require(ok, "send");
    }
}
