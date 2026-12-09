// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Ether pool issuing LP shares; virtualPrice() = Ether per LP share.
contract EthPool {
    uint256 public totalEth;
    uint256 public totalLp;
    mapping(address => uint256) public lpBalance;

    function addLiquidity() external payable returns (uint256 lp) {
        lp = totalLp == 0 ? msg.value : msg.value * totalLp / totalEth;
        totalEth += msg.value;
        totalLp += lp;
        lpBalance[msg.sender] += lp;
    }

    function transferLp(address to, uint256 lp) external {
        lpBalance[msg.sender] -= lp;
        lpBalance[to] += lp;
    }

    function removeLiquidity(uint256 lp) external returns (uint256 amount) {
        amount = lp * totalEth / totalLp;
        lpBalance[msg.sender] -= lp;
        totalLp -= lp;
        (bool ok,) = msg.sender.call{value: amount}("");
        require(ok, "send failed");
        totalEth -= amount;
    }

    function virtualPrice() external view returns (uint256) {
        return totalEth * 1e18 / totalLp;
    }
}

/// Lends Ether against LP shares valued at the pool's virtualPrice (80% LTV).
contract LpLending {
    EthPool public immutable pool;
    mapping(address => uint256) public collateralLp;
    mapping(address => uint256) public debt;

    constructor(EthPool pool_) {
        pool = pool_;
    }

    receive() external payable {}

    /// Caller must first transferLp() the shares to this contract.
    function depositCollateral(uint256 lp) external {
        require(pool.lpBalance(address(this)) >= _totalCollateral + lp, "lp not received");
        _totalCollateral += lp;
        collateralLp[msg.sender] += lp;
    }

    uint256 internal _totalCollateral;

    function borrow(uint256 amount) external {
        debt[msg.sender] += amount;
        uint256 value = collateralLp[msg.sender] * pool.virtualPrice() / 1e18;
        require(debt[msg.sender] * 10_000 <= value * 8000, "undercollateralised");
        (bool ok,) = msg.sender.call{value: amount}("");
        require(ok, "send failed");
    }
}
