// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

/// Linear vesting of pre-funded token grants.
contract Vesting {
    struct Grant {
        uint256 total;
        uint256 start;
        uint256 duration;
        uint256 released;
    }

    Token public immutable token;
    address public immutable admin = msg.sender;
    mapping(address => Grant) public grants;

    constructor(Token token_) {
        token = token_;
    }

    function addGrant(address beneficiary, uint256 total, uint256 duration) external {
        require(msg.sender == admin, "not admin");
        grants[beneficiary] = Grant(total, block.timestamp, duration, 0);
    }

    function vested(address beneficiary) public view returns (uint256) {
        Grant storage g = grants[beneficiary];
        uint256 elapsed = block.timestamp - g.start;
        return elapsed >= g.duration ? g.total : g.total * elapsed / g.duration;
    }

    function release() external returns (uint256 amount) {
        Grant storage g = grants[msg.sender];
        amount = vested(msg.sender) - g.released;
        g.released = amount;
        token.transfer(msg.sender, amount);
    }
}
