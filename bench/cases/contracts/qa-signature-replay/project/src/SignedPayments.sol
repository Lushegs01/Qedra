// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Ether accounts whose owners can authorise payments off-chain; anyone may relay them.
contract SignedPayments {
    mapping(address => uint256) public balanceOf;

    function deposit() external payable {
        balanceOf[msg.sender] += msg.value;
    }

    function paymentHash(address from, address to, uint256 amount) public view returns (bytes32) {
        return keccak256(abi.encode(address(this), block.chainid, from, to, amount));
    }

    function pay(address from, address payable to, uint256 amount, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", paymentHash(from, to, amount)));
        require(ecrecover(digest, v, r, s) == from, "bad signature");
        balanceOf[from] -= amount;
        to.transfer(amount);
    }
}
