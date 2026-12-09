// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

/// Constant-product pool (no fee) between TKN and USD.
contract Pair {
    Token public immutable tkn;
    Token public immutable usd;
    uint256 public reserveTkn;
    uint256 public reserveUsd;

    constructor(Token tkn_, Token usd_) {
        tkn = tkn_;
        usd = usd_;
    }

    function addLiquidity(uint256 tknAmount, uint256 usdAmount) external {
        tkn.transferFrom(msg.sender, address(this), tknAmount);
        usd.transferFrom(msg.sender, address(this), usdAmount);
        reserveTkn += tknAmount;
        reserveUsd += usdAmount;
    }

    function swapUsdForTkn(uint256 usdIn) external returns (uint256 out) {
        out = reserveTkn * usdIn / (reserveUsd + usdIn);
        usd.transferFrom(msg.sender, address(this), usdIn);
        tkn.transfer(msg.sender, out);
        reserveUsd += usdIn;
        reserveTkn -= out;
    }

    function swapTknForUsd(uint256 tknIn) external returns (uint256 out) {
        out = reserveUsd * tknIn / (reserveTkn + tknIn);
        tkn.transferFrom(msg.sender, address(this), tknIn);
        usd.transfer(msg.sender, out);
        reserveTkn += tknIn;
        reserveUsd -= out;
    }

    /// USD per TKN, 18 decimals.
    function spotPrice() external view returns (uint256) {
        return reserveUsd * 1e18 / reserveTkn;
    }
}

/// Lends USD against TKN collateral at 50% loan-to-value.
contract Lending {
    Token public immutable tkn;
    Token public immutable usd;
    Pair public immutable pair;
    address public immutable owner = msg.sender;
    uint256 public referencePrice; // owner-maintained feed (USD per TKN, 18 decimals)
    mapping(address => uint256) public collateral;
    mapping(address => uint256) public debt;

    constructor(Token tkn_, Token usd_, Pair pair_) {
        tkn = tkn_;
        usd = usd_;
        pair = pair_;
    }

    function setReferencePrice(uint256 price_) external {
        require(msg.sender == owner, "not owner");
        referencePrice = price_;
    }

    function price() public view returns (uint256) {
        return pair.spotPrice();
    }

    function depositCollateral(uint256 amount) external {
        tkn.transferFrom(msg.sender, address(this), amount);
        collateral[msg.sender] += amount;
    }

    function borrow(uint256 amount) external {
        debt[msg.sender] += amount;
        require(debt[msg.sender] * 2 <= collateral[msg.sender] * price() / 1e18, "undercollateralised");
        usd.transfer(msg.sender, amount);
    }
}
