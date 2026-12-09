// SPDX-License-Identifier: UNLICENSED
// QEDRA benchmark (authored case).
pragma solidity 0.8.39;

/// Vault paying out owner-signed withdrawal vouchers (one nonce per owner).
contract VoucherVault {
    address public immutable owner;
    mapping(uint256 => bool) public used;

    constructor(address owner_) payable {
        owner = owner_;
    }

    function voucherHash(address to, uint256 amount, uint256 nonce) public pure returns (bytes32) {
        return keccak256(abi.encode(to, amount, nonce));
    }

    function redeem(address payable to, uint256 amount, uint256 nonce, uint8 v, bytes32 r, bytes32 s) external {
        require(!used[nonce], "used");
        require(ecrecover(voucherHash(to, amount, nonce), v, r, s) == owner, "bad signature");
        used[nonce] = true;
        to.transfer(amount);
    }
}
