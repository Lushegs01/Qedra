// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// English auction that refunds the previous highest bidder when outbid.
contract Auction {
    address public highestBidder;
    uint256 public highestBid;

    function bid() external payable {
        require(msg.value > highestBid, "bid too low");
        address previous = highestBidder;
        uint256 refund = highestBid;
        highestBidder = msg.sender;
        highestBid = msg.value;
        if (previous != address(0)) {
            (bool ok,) = previous.call{value: refund}("");
            require(ok, "refund failed");
        }
    }
}
