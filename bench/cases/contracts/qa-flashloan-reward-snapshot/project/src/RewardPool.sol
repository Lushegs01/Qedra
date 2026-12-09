// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

interface IFlashBorrower {
    function onFlashLoan(uint256 amount) external;
}

/// Free flash loans of the staking token (repay in the same call).
contract FlashLender {
    Token public immutable token;

    constructor(Token token_) {
        token = token_;
    }

    function flashLoan(uint256 amount) external {
        uint256 before = token.balanceOf(address(this));
        token.transfer(msg.sender, amount);
        IFlashBorrower(msg.sender).onFlashLoan(amount);
        require(token.balanceOf(address(this)) >= before, "not repaid");
    }
}

/// Stakers share each round's reward in proportion to their stake.
contract RewardPool {
    Token public immutable stakeToken;
    Token public immutable rewardToken;
    address public immutable owner = msg.sender;
    uint256 public totalStaked;
    uint256 public round;
    uint256 public roundStart;
    uint256 public roundReward;
    mapping(address => uint256) public staked;
    mapping(address => uint256) public lastStakeTime;
    mapping(address => uint256) public lastClaimedRound;

    constructor(Token stake_, Token reward_) {
        stakeToken = stake_;
        rewardToken = reward_;
    }

    function stake(uint256 amount) external {
        stakeToken.transferFrom(msg.sender, address(this), amount);
        staked[msg.sender] += amount;
        totalStaked += amount;
        lastStakeTime[msg.sender] = block.timestamp;
    }

    function unstake(uint256 amount) external {
        staked[msg.sender] -= amount;
        totalStaked -= amount;
        stakeToken.transfer(msg.sender, amount);
    }

    function startRound(uint256 amount) external {
        require(msg.sender == owner, "not owner");
        rewardToken.transferFrom(msg.sender, address(this), amount);
        round += 1;
        roundStart = block.timestamp;
        roundReward = amount;
    }

    function claim() external returns (uint256 reward) {
        require(lastClaimedRound[msg.sender] < round, "already claimed");
        lastClaimedRound[msg.sender] = round;
        reward = roundReward * staked[msg.sender] / totalStaked;
        rewardToken.transfer(msg.sender, reward);
    }
}
