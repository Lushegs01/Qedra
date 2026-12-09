// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
pragma solidity ^0.8.20;

/// Sample 3: an EIP-1967 style proxy with an admin, plus two implementations.
/// Exercises delegatecall, storage in hashed slots, inline-assembly fallback and upgrade-time storage layout.
/// KNOWN BUG (deliberate): CounterV2 inserts a variable BEFORE `count`, so after upgrade `count` reads the slot
/// that used to hold `owner` (storage-layout collision).
contract MiniProxy {
    // bytes32(uint256(keccak256("eip1967.proxy.implementation")) - 1)
    bytes32 internal constant IMPL_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;
    // bytes32(uint256(keccak256("eip1967.proxy.admin")) - 1)
    bytes32 internal constant ADMIN_SLOT = 0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103;

    constructor(address impl, address admin_) {
        assembly {
            sstore(IMPL_SLOT, impl)
            sstore(ADMIN_SLOT, admin_)
        }
    }

    function _admin() internal view returns (address a) {
        assembly {
            a := sload(ADMIN_SLOT)
        }
    }

    function upgradeTo(address newImpl) external {
        require(msg.sender == _admin(), "not admin");
        assembly {
            sstore(IMPL_SLOT, newImpl)
        }
    }

    fallback() external payable {
        assembly {
            let impl := sload(IMPL_SLOT)
            calldatacopy(0, 0, calldatasize())
            let ok := delegatecall(gas(), impl, 0, calldatasize(), 0, 0)
            returndatacopy(0, 0, returndatasize())
            switch ok
            case 0 { revert(0, returndatasize()) }
            default { return(0, returndatasize()) }
        }
    }

    receive() external payable {}
}

contract CounterV1 {
    address public owner; // slot 0
    uint256 public count; // slot 1
    bool private initialized; // slot 2

    function initialize(address owner_) external {
        require(!initialized, "initialized");
        initialized = true;
        owner = owner_;
    }

    function increment() external {
        require(msg.sender == owner, "not owner");
        count += 1;
    }
}

contract CounterV2 {
    uint256 public version; // slot 0  <-- inserted: collides with V1.owner
    address public owner; // slot 1  <-- now reads V1.count
    uint256 public count; // slot 2  <-- now reads V1.initialized
    bool private initialized; // slot 3

    function increment() external {
        require(msg.sender == owner, "not owner");
        count += 1;
    }
}
