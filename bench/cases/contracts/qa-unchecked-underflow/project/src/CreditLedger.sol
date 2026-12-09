// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Prepaid ledger: Ether in, internal credits out, transferable and redeemable.
contract CreditLedger {
    mapping(address => uint256) public credits;

    function buy() external payable {
        credits[msg.sender] += msg.value;
    }

    function transfer(address to, uint256 amount) external {
        unchecked {
            credits[msg.sender] -= amount; // "gas optimisation"
            credits[to] += amount;
        }
    }

    function redeem(uint256 amount) external {
        credits[msg.sender] -= amount;
        payable(msg.sender).transfer(amount);
    }
}
