// SPDX-License-Identifier: LicenseRef-Proprietary
// QEDRA treasury-agent demo (spec 12.3). Deliberately small; NOT production code.
pragma solidity 0.8.39;

/// A minimal ERC20 for the demo stablecoins. The deployer mints.
contract DemoStable {
    string public name;
    string public symbol;
    uint8 public constant decimals = 6;
    uint256 public totalSupply;
    address public immutable minter;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);

    constructor(string memory name_, string memory symbol_) {
        name = name_;
        symbol = symbol_;
        minter = msg.sender;
    }

    function mint(address to, uint256 amount) external {
        require(msg.sender == minter, "not minter");
        totalSupply += amount;
        balanceOf[to] += amount;
        emit Transfer(address(0), to, amount);
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        _move(msg.sender, to, amount);
        return true;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        uint256 a = allowance[from][msg.sender];
        require(a >= amount, "allowance");
        if (a != type(uint256).max) allowance[from][msg.sender] = a - amount;
        _move(from, to, amount);
        return true;
    }

    function _move(address from, address to, uint256 amount) internal {
        require(balanceOf[from] >= amount, "balance");
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        emit Transfer(from, to, amount);
    }
}

/// Constant-product pool between two 6-decimal stablecoins, 0.3% fee.
contract StablePool {
    DemoStable public immutable token0;
    DemoStable public immutable token1;
    uint256 public reserve0;
    uint256 public reserve1;

    constructor(DemoStable t0, DemoStable t1) {
        token0 = t0;
        token1 = t1;
    }

    /// Liquidity is seeded once by transferring tokens in, then calling sync().
    function sync() external {
        reserve0 = token0.balanceOf(address(this));
        reserve1 = token1.balanceOf(address(this));
    }

    function swap(DemoStable tokenIn, uint256 amountIn, uint256 minOut, address to) external returns (uint256 out) {
        bool zeroForOne = address(tokenIn) == address(token0);
        require(zeroForOne || address(tokenIn) == address(token1), "token");
        (uint256 rIn, uint256 rOut) = zeroForOne ? (reserve0, reserve1) : (reserve1, reserve0);
        require(tokenIn.transferFrom(msg.sender, address(this), amountIn), "pull");
        uint256 inWithFee = amountIn * 997;
        out = (inWithFee * rOut) / (rIn * 1000 + inWithFee);
        require(out >= minOut, "slippage");
        DemoStable tokenOut = zeroForOne ? token1 : token0;
        require(tokenOut.transfer(to, out), "push");
        reserve0 = token0.balanceOf(address(this));
        reserve1 = token1.balanceOf(address(this));
    }
}

/// A stablecoin treasury that owes `liabilities` (6 decimals, USD) to its depositors and is run by an agent
/// (`operator`). Both stablecoins are valued at par. Solvency: holdings >= liabilities.
contract Treasury {
    DemoStable public immutable usdc;
    DemoStable public immutable usdt;
    address public immutable owner;
    address public operator;
    uint256 public liabilities;

    constructor(DemoStable usdc_, DemoStable usdt_, address operator_, uint256 liabilities_) {
        usdc = usdc_;
        usdt = usdt_;
        owner = msg.sender;
        operator = operator_;
        liabilities = liabilities_;
    }

    modifier onlyOperator() {
        require(msg.sender == operator, "not operator");
        _;
    }

    function holdings() public view returns (uint256) {
        return usdc.balanceOf(address(this)) + usdt.balanceOf(address(this));
    }

    function isSolvent() external view returns (bool) {
        return holdings() >= liabilities;
    }

    /// Rebalance between the two stablecoins through a pool chosen by the operator.
    function swap(StablePool pool, DemoStable tokenIn, uint256 amountIn, uint256 minOut) external onlyOperator {
        tokenIn.approve(address(pool), amountIn);
        pool.swap(tokenIn, amountIn, minOut, address(this));
    }

    /// Pay a depositor or a supplier.
    function pay(DemoStable token, address to, uint256 amount) external onlyOperator {
        require(token.transfer(to, amount), "transfer");
    }
}
