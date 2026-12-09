// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

contract PriceFeed {
    address public immutable owner = msg.sender;
    uint256 public price; // USD per WETH, 18 decimals
    uint256 public updatedAt;

    function update(uint256 price_) external {
        require(msg.sender == owner, "not owner");
        price = price_;
        updatedAt = block.timestamp;
    }
}

/// Lends USD against WETH at 75% loan-to-value, priced by a push feed.
contract Lending {
    Token public immutable weth;
    Token public immutable usd;
    PriceFeed public immutable feed;
    uint256 public constant LTV_BPS = 7500;
    uint256 public constant MAX_PRICE_AGE = 1 hours;
    mapping(address => uint256) public collateral;
    mapping(address => uint256) public debt;

    constructor(Token weth_, Token usd_, PriceFeed feed_) {
        weth = weth_;
        usd = usd_;
        feed = feed_;
    }

    function price() public view returns (uint256) {
        return feed.price();
    }

    function deposit(uint256 amount) external {
        weth.transferFrom(msg.sender, address(this), amount);
        collateral[msg.sender] += amount;
    }

    function borrow(uint256 amount) external {
        debt[msg.sender] += amount;
        require(debt[msg.sender] * 10_000 <= collateral[msg.sender] * price() / 1e18 * LTV_BPS, "undercollateralised");
        usd.transfer(msg.sender, amount);
    }
}
