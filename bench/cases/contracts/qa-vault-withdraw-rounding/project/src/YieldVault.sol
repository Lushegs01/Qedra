// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

/// Yield vault with an ERC4626-style withdraw(assets): burns the shares worth `assets`.
contract YieldVault {
    Token public immutable asset;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;

    constructor(Token asset_) {
        asset = asset_;
    }

    function totalAssets() public view returns (uint256) {
        return asset.balanceOf(address(this));
    }

    function deposit(uint256 assets) external returns (uint256 shares) {
        uint256 supply = totalSupply;
        shares = supply == 0 ? assets : assets * supply / totalAssets();
        asset.transferFrom(msg.sender, address(this), assets);
        totalSupply += shares;
        balanceOf[msg.sender] += shares;
    }

    function previewWithdraw(uint256 assets) public view returns (uint256) {
        uint256 supply = totalSupply;
        return supply == 0 ? assets : assets * supply / totalAssets();
    }

    function withdraw(uint256 assets) external returns (uint256 shares) {
        shares = previewWithdraw(assets);
        balanceOf[msg.sender] -= shares;
        totalSupply -= shares;
        asset.transfer(msg.sender, assets);
    }
}
