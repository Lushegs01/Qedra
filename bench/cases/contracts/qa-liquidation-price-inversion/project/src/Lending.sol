// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

contract Oracle {
    address public immutable owner = msg.sender;
    mapping(address => uint256) public price; // USD per whole token, 18 decimals

    function setPrice(address asset, uint256 p) external {
        require(msg.sender == owner, "not owner");
        price[asset] = p;
    }
}

/// Lends USD against WETH collateral; liquidators repay debt and seize collateral plus 10%.
contract Lending {
    Token public immutable weth;
    Token public immutable usd;
    Oracle public immutable oracle;
    uint256 public constant LTV_BPS = 8000;
    uint256 public constant BONUS_BPS = 11_000;
    mapping(address => uint256) public collateral;
    mapping(address => uint256) public debt;

    constructor(Token weth_, Token usd_, Oracle oracle_) {
        weth = weth_;
        usd = usd_;
        oracle = oracle_;
    }

    function healthy(address user) public view returns (bool) {
        uint256 debtValue = debt[user] * oracle.price(address(usd));
        uint256 collValue = collateral[user] * oracle.price(address(weth));
        return debtValue * 10_000 <= collValue * LTV_BPS;
    }

    function deposit(uint256 amount) external {
        weth.transferFrom(msg.sender, address(this), amount);
        collateral[msg.sender] += amount;
    }

    function borrow(uint256 amount) external {
        debt[msg.sender] += amount;
        require(healthy(msg.sender), "unhealthy");
        usd.transfer(msg.sender, amount);
    }

    function liquidate(address user, uint256 repayAmount) external {
        require(!healthy(user), "healthy");
        usd.transferFrom(msg.sender, address(this), repayAmount);
        debt[user] -= repayAmount;
        uint256 seize = repayAmount * oracle.price(address(weth)) / oracle.price(address(usd)) * BONUS_BPS / 10_000;
        if (seize > collateral[user]) seize = collateral[user];
        collateral[user] -= seize;
        weth.transfer(msg.sender, seize);
    }
}
