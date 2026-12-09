// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// ERC20 with per-account balance checkpoints (block number -> balance); only the deployer mints.
contract VoteToken {
    struct Checkpoint {
        uint256 fromBlock;
        uint256 balance;
    }

    address public immutable minter = msg.sender;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;
    mapping(address => Checkpoint[]) internal checkpoints;

    function mint(address to, uint256 amount) external {
        require(msg.sender == minter, "not minter");
        totalSupply += amount;
        balanceOf[to] += amount;
        _checkpoint(to);
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        _move(msg.sender, to, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        uint256 allowed = allowance[from][msg.sender];
        if (allowed != type(uint256).max) allowance[from][msg.sender] = allowed - amount;
        _move(from, to, amount);
        return true;
    }

    /// Balance of `account` at the end of block `blockNumber`.
    function balanceOfAt(address account, uint256 blockNumber) external view returns (uint256) {
        Checkpoint[] storage cps = checkpoints[account];
        for (uint256 i = cps.length; i > 0; i--) {
            if (cps[i - 1].fromBlock <= blockNumber) return cps[i - 1].balance;
        }
        return 0;
    }

    function _move(address from, address to, uint256 amount) internal {
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        _checkpoint(from);
        _checkpoint(to);
    }

    function _checkpoint(address account) internal {
        Checkpoint[] storage cps = checkpoints[account];
        if (cps.length > 0 && cps[cps.length - 1].fromBlock == block.number) {
            cps[cps.length - 1].balance = balanceOf[account];
        } else {
            cps.push(Checkpoint(block.number, balanceOf[account]));
        }
    }
}
