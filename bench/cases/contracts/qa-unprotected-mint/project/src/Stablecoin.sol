// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Stablecoin; only the issuer is meant to mint.
contract Stablecoin {
    address public immutable issuer = msg.sender;
    address public redeemer;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;

    function setRedeemer(address redeemer_) external {
        require(msg.sender == issuer, "not issuer");
        redeemer = redeemer_;
    }

    function mint(address to, uint256 amount) external {
        totalSupply += amount;
        balanceOf[to] += amount;
    }

    function burnFrom(address from, uint256 amount) external {
        require(msg.sender == redeemer, "not redeemer");
        balanceOf[from] -= amount;
        totalSupply -= amount;
    }
}

/// Redeems stablecoins 1:1 for Ether reserves.
contract Redeemer {
    Stablecoin public immutable coin;

    constructor(Stablecoin coin_) {
        coin = coin_;
    }

    receive() external payable {}

    function redeem(uint256 amount) external {
        coin.burnFrom(msg.sender, amount);
        payable(msg.sender).transfer(amount);
    }
}
