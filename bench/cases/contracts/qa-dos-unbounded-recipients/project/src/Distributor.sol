// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

import {Token} from "./Token.sol";

/// Pays a fixed share of each distribution to every registered recipient.
contract Distributor {
    Token public immutable token;
    address public immutable owner = msg.sender;
    address[] public recipients;

    constructor(Token token_) {
        token = token_;
    }

    function register(address recipient) external {
        recipients.push(recipient);
    }

    function distribute(uint256 perRecipient) external {
        require(msg.sender == owner, "not owner");
        for (uint256 i = 0; i < recipients.length; i++) {
            token.transfer(recipients[i], perRecipient);
        }
    }
}
