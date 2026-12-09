// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {VoteToken} from "./VoteToken.sol";

interface IFlashBorrower {
    function onFlashLoan(uint256 amount) external;
}

contract FlashLender {
    VoteToken public immutable token;

    constructor(VoteToken token_) {
        token = token_;
    }

    function flashLoan(uint256 amount) external {
        uint256 before = token.balanceOf(address(this));
        token.transfer(msg.sender, amount);
        IFlashBorrower(msg.sender).onFlashLoan(amount);
        require(token.balanceOf(address(this)) >= before, "not repaid");
    }
}

/// Token-weighted governor: a proposal with more than half the supply voting for it executes.
contract Governor {
    struct Proposal {
        address target;
        bytes data;
        uint256 snapshotBlock;
        uint256 forVotes;
        bool executed;
    }

    VoteToken public immutable token;
    Proposal[] public proposals;
    mapping(uint256 => mapping(address => bool)) public voted;

    constructor(VoteToken token_) {
        token = token_;
    }

    function propose(address target, bytes calldata data) external returns (uint256 id) {
        proposals.push(Proposal(target, data, block.number, 0, false));
        id = proposals.length - 1;
    }

    function vote(uint256 id) external {
        Proposal storage p = proposals[id];
        require(!voted[id][msg.sender], "voted");
        voted[id][msg.sender] = true;
        p.forVotes += token.balanceOf(msg.sender);
    }

    function execute(uint256 id) external {
        Proposal storage p = proposals[id];
        require(!p.executed, "executed");
        require(p.forVotes * 2 > token.totalSupply(), "not passed");
        p.executed = true;
        (bool ok,) = p.target.call(p.data);
        require(ok, "call failed");
    }
}

/// Holds protocol funds; only the governor can move them.
contract Treasury {
    address public immutable governor;

    constructor(address governor_) {
        governor = governor_;
    }

    function pay(VoteToken token, address to, uint256 amount) external {
        require(msg.sender == governor, "not governor");
        token.transfer(to, amount);
    }
}
