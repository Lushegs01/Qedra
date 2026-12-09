// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

/// Single-asset lending market: deposits are collateral, loans are in the same token.
contract Market {
    Token public immutable token;
    uint256 public constant LTV_BPS = 9000;
    uint256 public constant LIQUIDATION_BONUS_BPS = 12_000;
    uint256 public reserves;
    mapping(address => uint256) public collateral;
    mapping(address => uint256) public debt;

    constructor(Token token_) {
        token = token_;
    }

    function healthy(address user) public view returns (bool) {
        return debt[user] * 10_000 <= collateral[user] * LTV_BPS;
    }

    function deposit(uint256 amount) external {
        token.transferFrom(msg.sender, address(this), amount);
        collateral[msg.sender] += amount;
    }

    function borrow(uint256 amount) external {
        debt[msg.sender] += amount;
        require(healthy(msg.sender), "unhealthy");
        token.transfer(msg.sender, amount);
    }

    function repay(uint256 amount) external {
        token.transferFrom(msg.sender, address(this), amount);
        debt[msg.sender] -= amount;
    }

    /// Gift part of one's collateral to the protocol reserves.
    function donateToReserves(uint256 amount) external {
        collateral[msg.sender] -= amount;
        reserves += amount;
    }

    function liquidate(address user, uint256 repayAmount) external {
        require(!healthy(user), "healthy");
        require(repayAmount <= debt[user], "repay exceeds debt");
        token.transferFrom(msg.sender, address(this), repayAmount);
        uint256 seize = repayAmount * LIQUIDATION_BONUS_BPS / 10_000;
        if (seize > collateral[user]) seize = collateral[user];
        debt[user] -= repayAmount;
        collateral[user] -= seize;
        token.transfer(msg.sender, seize);
    }
}
