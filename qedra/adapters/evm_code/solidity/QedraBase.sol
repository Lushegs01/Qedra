// SPDX-License-Identifier: LicenseRef-QEDRA-Proprietary
// QEDRA property templates (M5). Copied into the analysed project's test tree inside the sandbox.
pragma solidity >=0.8.20;

import {Test} from "forge-std/Test.sol";
import {Vm, VmSafe} from "forge-std/Vm.sol";

/// An attacker-controlled contract. It accepts Ether and answers every callback with its own selector (the
/// ERC721/ERC1155/flash-loan convention), so protocols that call back into the caller see a well-behaved contract.
/// M5 attackers never re-enter: exploits that need attacker code to make calls are outside the M5 scope
/// (max_call_depth = 2 in every result that uses this contract).
contract QedraAttacker {
    bool internal qRevert; // a PoC replaying a Halmos model whose callbacks reverted sets this

    function qedraSetRevert(bool r) external {
        qRevert = r;
    }

    receive() external payable {
        require(!qRevert, "qedra: attacker callback reverts");
    }

    fallback(bytes calldata) external payable returns (bytes memory) {
        require(!qRevert, "qedra: attacker callback reverts");
        return abi.encode(msg.sig);
    }
}

interface QedraSVM {
    function createUint256(string calldata name) external returns (uint256);
    function createBool(string calldata name) external returns (bool);
    function createBytes32(string calldata name) external returns (bytes32);
    function createBytes(uint256 len, string calldata name) external returns (bytes memory);
}

/// The Halmos attacker: on every callback it either reverts or answers with its selector, chosen symbolically.
/// It never makes a call, so every execution of call depth <= 2 is explored and nothing deeper is claimed.
contract QedraSymAttacker {
    QedraSVM internal constant SVM = QedraSVM(address(uint160(uint256(keccak256("svm cheat code")))));

    receive() external payable {
        if (SVM.createBool("cb_revert")) revert("qedra: attacker callback reverts");
    }

    fallback(bytes calldata) external payable returns (bytes memory) {
        if (SVM.createBool("cb_revert")) revert("qedra: attacker callback reverts");
        return abi.encode(msg.sig);
    }
}

/// An honest ERC-3156 borrower: repays amount + fee and returns the success value.
/// A well-behaved ERC3156 borrower: repays amount + fee. The callback's return value is configurable because some
/// lenders expect a non-standard one (e.g. keccak256("IERC3156FlashBorrower.onFlashLoan") instead of EIP-3156's).
contract QedraBorrower {
    bytes32 internal immutable MAGIC;

    constructor(bytes32 magic) {
        MAGIC = magic;
    }

    function onFlashLoan(address, address token, uint256 amount, uint256 fee, bytes calldata)
        external
        returns (bytes32)
    {
        (bool ok,) = token.call(abi.encodeWithSignature("approve(address,uint256)", msg.sender, amount + fee));
        require(ok, "qedra: approve failed");
        return MAGIC;
    }
}

/// Shared state and property predicates. A generated harness inherits the project's own fixture (its test contract,
/// with its test functions removed) and this base, and calls `_qedraInit` after the fixture's setUp.
abstract contract QedraBase is Test {
    bytes32 internal constant IMPL_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;
    uint256 internal constant ATTACKER_ETH = 1_000_000 ether;

    /// H-12/H-13 workaround (D-101): Halmos returns a symbolic address from vm.addr, so a fixture that calls
    /// makeAddr gets a multi-path setUp and no symbolic result at all. Every QEDRA harness (Foundry and Halmos alike)
    /// uses this concrete, name-derived address instead, so both tools see the same accounts. No key is derived:
    /// fixtures that sign with makeAddrAndKey are unaffected (and stay symbolic under Halmos).
    function makeAddr(string memory name) internal virtual override returns (address addr) {
        addr = address(uint160(uint256(keccak256(abi.encodePacked("qedra.makeAddr:", name)))));
        vm.label(addr, name);
    }

    bool internal qSymbolic; // Halmos mode: no snapshot-based probes, no token funding via stdstore
    bool internal qNoFunding; // benchmark post-exploit check: the fixture's own exploit runs, QEDRA's attackers stay idle
    address internal qAttacker;
    address internal qAttackerContract;
    address[] internal qAttackers;
    address[] internal qExtraAttackers; // attack search: the runner contract (D-100), funded like any attacker
    address[] internal qProtocol; // fixture contracts: the system under analysis
    address[] internal qBystanders; // fixture accounts without code (deployer, users, ...)
    address[] internal qAssets; // address(0) = Ether, then every protocol contract that answers balanceOf
    mapping(address => mapping(address => uint256)) internal qInit; // account => asset => balance after setUp
    mapping(address => address) internal qInitOwner;
    mapping(address => bytes32) internal qInitImpl;
    mapping(address => uint256) internal qInitK;
    mapping(address => mapping(address => bool)) internal qInitFlash; // lender => token => loan offered
    mapping(address => address) internal qVaultAsset;
    mapping(address => bool) internal qHasRoles;

    /// Generated per fixture: the fixture's contract- and address-typed state variables.
    function _qedraFixtureAccounts() internal view virtual returns (address[] memory);

    /// Generated per fixture, used in Halmos mode where a vm.addr/makeAddr address is symbolic and any comparison
    /// on it would fork setUp: contract-typed variables are the protocol, address-typed ones the bystanders.
    function _qedraFixtureContracts() internal view virtual returns (address[] memory);
    function _qedraFixtureEOAs() internal view virtual returns (address[] memory);

    function _qedraInit() internal {
        qAttacker = qSymbolic ? address(uint160(uint256(keccak256("qedra-attacker")))) : makeAddr("qedra-attacker");
        qAttackerContract = qSymbolic ? address(new QedraSymAttacker()) : address(new QedraAttacker());
        qAttackers.push(qAttacker);
        qAttackers.push(qAttackerContract);
        for (uint256 i = 0; i < qExtraAttackers.length; i++) qAttackers.push(qExtraAttackers[i]);
        qAssets.push(address(0));
        if (qSymbolic) {
            address[] memory cs = _qedraFixtureContracts();
            for (uint256 i = 0; i < cs.length; i++) {
                qProtocol.push(cs[i]);
                if (_qIsToken(cs[i])) qAssets.push(cs[i]);
            }
            address[] memory es = _qedraFixtureEOAs();
            for (uint256 i = 0; i < es.length; i++) qBystanders.push(es[i]);
            for (uint256 i = 0; i < qAttackers.length; i++) vm.deal(qAttackers[i], ATTACKER_ETH);
            _qedraSnapshot();
            return;
        }
        address[] memory acc = _qedraFixtureAccounts();
        for (uint256 i = 0; i < acc.length; i++) {
            address a = acc[i];
            if (a == address(0) || _qIn(qProtocol, a) || _qIn(qBystanders, a) || _qIn(qAttackers, a)) continue;
            if (a.code.length > 0) {
                qProtocol.push(a);
                if (_qIsToken(a)) qAssets.push(a);
            } else {
                qBystanders.push(a);
            }
        }
        for (uint256 i = 0; i < qAttackers.length && !qNoFunding; i++) {
            vm.deal(qAttackers[i], ATTACKER_ETH);
            for (uint256 j = 1; j < qAssets.length && !qSymbolic; j++) {
                try this.qedraDeal(qAssets[j], qAttackers[i], _qFunding(qAssets[j])) {} catch {}
            }
        }
        _qedraSnapshot();
    }

    /// Halmos mode cannot use stdstore: the attacker EOA instead receives any amount of every token a fixture
    /// account without code holds (recorded on the scope as attacker_token_capital(source=fixture_accounts)).
    function _qSymbolicCapital() internal {
        // Called at the start of each Halmos check (Halmos requires a single-path setUp); balances are then
        // re-snapshotted so the property compares against the funded state. Fixture accounts are assumed pairwise
        // distinct, non-zero and without code (Halmos leaves vm.addr results unconstrained).
        address[] memory all = _qTracked();
        for (uint256 i = 0; i < qBystanders.length; i++) {
            vm.assume(qBystanders[i] != address(0) && qBystanders[i].code.length == 0);
            for (uint256 k = 0; k < all.length; k++) {
                if (k != qAttackers.length + qProtocol.length + i) vm.assume(all[k] != qBystanders[i]);
            }
        }
        QedraSVM svm = QedraSVM(address(uint160(uint256(keccak256("svm cheat code")))));
        for (uint256 j = 1; j < qAssets.length; j++) {
            for (uint256 i = 0; i < qBystanders.length; i++) {
                uint256 bal = _qBal(qBystanders[i], qAssets[j]);
                if (bal == 0) continue;
                uint256 x = svm.createUint256("capital");
                vm.assume(x <= bal);
                vm.prank(qBystanders[i]);
                (bool ok,) = qAssets[j].call(abi.encodeWithSignature("transfer(address,uint256)", qAttacker, x));
                ok;
            }
        }
        _qedraSnapshot();
    }

    function qedraDeal(address token, address to, uint256 amount) external {
        require(msg.sender == address(this), "qedra: internal");
        deal(token, to, amount);
    }

    /// Attacker token capital: ten times the largest balance any fixture account holds (at least 1e24 units).
    function _qFunding(address token) internal view returns (uint256 m) {
        m = 1e24;
        for (uint256 i = 0; i < qProtocol.length; i++) {
            uint256 b = _qBal(qProtocol[i], token);
            if (b > m / 10 && b < type(uint128).max) m = b * 10;
        }
        for (uint256 i = 0; i < qBystanders.length; i++) {
            uint256 b = _qBal(qBystanders[i], token);
            if (b > m / 10 && b < type(uint128).max) m = b * 10;
        }
    }

    function _qedraSnapshot() internal {
        address[] memory all = _qTracked();
        for (uint256 i = 0; i < all.length; i++) {
            for (uint256 j = 0; j < qAssets.length; j++) {
                qInit[all[i]][qAssets[j]] = _qBal(all[i], qAssets[j]);
            }
        }
        for (uint256 i = 0; i < qProtocol.length; i++) {
            address p = qProtocol[i];
            qInitOwner[p] = _qOwner(p);
            qInitImpl[p] = vm.load(p, IMPL_SLOT);
            qInitK[p] = _qK(p);
            if (qSymbolic) continue;
            qVaultAsset[p] = _qVaultAssetOf(p);
            (bool okR, bytes memory rr) =
                p.staticcall(abi.encodeWithSignature("hasRole(bytes32,address)", bytes32(0), address(this)));
            qHasRoles[p] = okR && rr.length == 32;
            for (uint256 j = 1; j < qAssets.length; j++) {
                qInitFlash[p][qAssets[j]] = _qMaxFlash(p, qAssets[j]) > 0 && _qFlashOk(p, qAssets[j]);
            }
        }
    }

    // ---- probes ----------------------------------------------------------------------------------------------

    function _qIn(address[] storage xs, address x) internal view returns (bool) {
        for (uint256 i = 0; i < xs.length; i++) {
            if (xs[i] == x) return true;
        }
        return false;
    }

    function _qTracked() internal view returns (address[] memory all) {
        all = new address[](qAttackers.length + qProtocol.length + qBystanders.length);
        uint256 n;
        for (uint256 i = 0; i < qAttackers.length; i++) all[n++] = qAttackers[i];
        for (uint256 i = 0; i < qProtocol.length; i++) all[n++] = qProtocol[i];
        for (uint256 i = 0; i < qBystanders.length; i++) all[n++] = qBystanders[i];
    }

    function _qIsToken(address a) internal view returns (bool) {
        (bool ok, bytes memory r) = a.staticcall(abi.encodeWithSelector(0x70a08231, address(this)));
        return ok && r.length == 32;
    }

    function _qBal(address acct, address asset) internal view returns (uint256) {
        if (asset == address(0)) return acct.balance;
        (bool ok, bytes memory r) = asset.staticcall(abi.encodeWithSelector(0x70a08231, acct));
        return ok && r.length == 32 ? abi.decode(r, (uint256)) : 0;
    }

    function _qOwner(address p) internal view returns (address) {
        (bool ok, bytes memory r) = p.staticcall(abi.encodeWithSignature("owner()"));
        return ok && r.length == 32 ? abi.decode(r, (address)) : address(0);
    }

    /// Constant product of a Uniswap-V2-style pair (getReserves), 0 when the contract is not one.
    function _qK(address p) internal view returns (uint256) {
        (bool ok, bytes memory r) = p.staticcall(abi.encodeWithSignature("getReserves()"));
        if (!ok || r.length < 64) return 0;
        (uint256 r0, uint256 r1) = abi.decode(r, (uint256, uint256));
        return r0 * r1;
    }

    // ---- properties ------------------------------------------------------------------------------------------

    /// no-free-lunch: no attacker account ends with more of some tracked asset and less of none while another
    /// fixture account (a protocol contract or a bystander) ends with less of some tracked asset.
    /// Benchmark post-exploit check only: after a case's exploit test ran, every account that is not protocol counts
    /// as a possible winner - fixture EOAs (the exploit's player) and every contract the exploit created.
    function _qPostExploitOutsiders(Vm.AccountAccess[] memory acc) internal {
        for (uint256 i = 0; i < qBystanders.length; i++) {
            if (!_qIn(qAttackers, qBystanders[i])) qAttackers.push(qBystanders[i]);
        }
        for (uint256 i = 0; i < acc.length; i++) {
            if (acc[i].kind != VmSafe.AccountAccessKind.Create) continue;
            address a = acc[i].account;
            if (!_qIn(qAttackers, a) && !_qIn(qProtocol, a)) qAttackers.push(a);
        }
    }

    /// Attack search (D-100): contracts the attack created are attacker accounts (they held nothing at setUp).
    function _qAddCreated(Vm.AccountAccess[] memory acc) internal {
        for (uint256 i = 0; i < acc.length; i++) {
            if (acc[i].kind != VmSafe.AccountAccessKind.Create) continue;
            address a = acc[i].account;
            if (!_qIn(qAttackers, a) && !_qIn(qProtocol, a) && !_qIn(qBystanders, a)) qAttackers.push(a);
        }
    }

    /// attacker-profit: the attackers taken together do not end with more of some tracked asset and less of none
    /// while a protocol contract or a bystander ends with less of some tracked asset. Moving funds between attacker
    /// accounts is neutral, so an attack may use helper contracts freely.
    function _qAttackersBreakEven() internal returns (bool) {
        bool gained;
        bool lost;
        for (uint256 j = 0; j < qAssets.length; j++) {
            uint256 now_;
            uint256 init;
            for (uint256 i = 0; i < qAttackers.length; i++) {
                now_ += _qBal(qAttackers[i], qAssets[j]);
                init += qInit[qAttackers[i]][qAssets[j]];
            }
            if (now_ > init) gained = true;
            if (now_ < init) lost = true;
            emit log_named_int(string.concat("qedra_attackers_delta:", vm.toString(qAssets[j])),
                               int256(now_) - int256(init));
        }
        for (uint256 i = 0; i < qProtocol.length + qBystanders.length; i++) {
            address x = i < qProtocol.length ? qProtocol[i] : qBystanders[i - qProtocol.length];
            for (uint256 j = 0; j < qAssets.length; j++) {
                int256 d = int256(_qBal(x, qAssets[j])) - int256(qInit[x][qAssets[j]]);
                if (d != 0) {
                    emit log_named_int(string.concat("qedra_delta:", vm.toString(x), ":", vm.toString(qAssets[j])), d);
                }
            }
        }
        return !(gained && !lost && _qSomeoneElseLost(address(0)));
    }

    function _qFreeLunchHolds(address[] memory outsiders) internal view returns (bool) {
        for (uint256 i = 0; i < outsiders.length; i++) {
            address o = outsiders[i];
            bool gained;
            bool lost;
            for (uint256 j = 0; j < qAssets.length; j++) {
                uint256 b = _qBal(o, qAssets[j]);
                uint256 b0 = qInit[o][qAssets[j]];
                if (b > b0) gained = true;
                if (b < b0) lost = true;
            }
            if (gained && !lost && _qSomeoneElseLost(o)) return false;
        }
        return true;
    }

    function _qSomeoneElseLost(address o) internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length + qBystanders.length; i++) {
            address x = i < qProtocol.length ? qProtocol[i] : qBystanders[i - qProtocol.length];
            if (x == o) continue;
            for (uint256 j = 0; j < qAssets.length; j++) {
                if (_qBal(x, qAssets[j]) < qInit[x][qAssets[j]]) return true;
            }
        }
        return false;
    }

    function _qInMem(address[] memory xs, address x) internal pure returns (bool) {
        for (uint256 i = 0; i < xs.length; i++) {
            if (xs[i] == x) return true;
        }
        return false;
    }

    function _qOwnerHolds() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitOwner[qProtocol[i]] != address(0) && _qOwner(qProtocol[i]) != qInitOwner[qProtocol[i]]) return false;
        }
        return true;
    }

    function _qImplHolds() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitImpl[qProtocol[i]] != bytes32(0) && vm.load(qProtocol[i], IMPL_SLOT) != qInitImpl[qProtocol[i]]) {
                return false;
            }
        }
        return true;
    }

    /// erc3156-liveness: an honest borrower can still flash-borrow one unit (and pay the fee) from every lender
    /// that offered a loan after setUp.
    function _qFlashHolds() internal returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            for (uint256 j = 1; j < qAssets.length; j++) {
                if (!qInitFlash[qProtocol[i]][qAssets[j]]) continue;
                if (!_qFlashOk(qProtocol[i], qAssets[j])) return false;
            }
        }
        return true;
    }

    function _qMaxFlash(address lender, address token) internal view returns (uint256) {
        (bool ok, bytes memory r) = lender.staticcall(abi.encodeWithSignature("maxFlashLoan(address)", token));
        return ok && r.length == 32 ? abi.decode(r, (uint256)) : 0;
    }

    /// Liveness probe: a borrower that repays in full can borrow 1 unit, answering with either callback value.
    function _qFlashOk(address lender, address token) internal returns (bool) {
        return _qFlashOkWith(lender, token, keccak256("ERC3156FlashBorrower.onFlashLoan"))
            || _qFlashOkWith(lender, token, keccak256("IERC3156FlashBorrower.onFlashLoan"));
    }

    function _qFlashOkWith(address lender, address token, bytes32 magic) internal returns (bool success) {
        uint256 snap = vm.snapshotState();
        uint256 amount = 1;
        (bool okFee, bytes memory rf) =
            lender.staticcall(abi.encodeWithSignature("flashFee(address,uint256)", token, amount));
        uint256 fee = okFee && rf.length == 32 ? abi.decode(rf, (uint256)) : 0;
        QedraBorrower b = new QedraBorrower(magic);
        if (fee > 0) {
            try this.qedraDeal(token, address(b), fee) {} catch {}
        }
        (success,) = lender.call(
            abi.encodeWithSignature("flashLoan(address,address,uint256,bytes)", address(b), token, amount, "")
        );
        vm.revertToState(snap);
    }

    /// erc4626-depositor: an honest deposit of one whole asset unit, redeemed at once, returns at least 99%.
    function _qVaultHolds() internal returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            address asset = qVaultAsset[qProtocol[i]];
            if (asset == address(0)) continue;
            if (!_qRoundTripOk(qProtocol[i], asset)) return false;
        }
        return true;
    }

    function _qVaultAssetOf(address v) internal view returns (address) {
        (bool ok, bytes memory r) = v.staticcall(abi.encodeWithSignature("asset()"));
        if (!ok || r.length != 32) return address(0);
        (bool ok2, bytes memory r2) = v.staticcall(abi.encodeWithSignature("convertToShares(uint256)", uint256(1)));
        return ok2 && r2.length == 32 ? abi.decode(r, (address)) : address(0);
    }

    function _qRoundTripOk(address vault, address asset) internal returns (bool) {
        uint256 snap = vm.snapshotState();
        address user = makeAddr("qedra-depositor");
        uint256 unit = 10 ** _qDecimals(asset);
        bool ok = true;
        try this.qedraDeal(asset, user, unit) {
            vm.startPrank(user);
            (bool a,) = asset.call(abi.encodeWithSignature("approve(address,uint256)", vault, unit));
            (bool d, bytes memory rd) = vault.call(abi.encodeWithSignature("deposit(uint256,address)", unit, user));
            if (a && d && rd.length == 32) {
                uint256 shares = abi.decode(rd, (uint256));
                (bool r, bytes memory rr) =
                    vault.call(abi.encodeWithSignature("redeem(uint256,address,address)", shares, user, user));
                uint256 back = r && rr.length == 32 ? abi.decode(rr, (uint256)) : 0;
                ok = back * 100 >= unit * 99;
            }
            vm.stopPrank();
        } catch {}
        vm.revertToState(snap);
        return ok;
    }

    function _qDecimals(address token) internal view returns (uint256) {
        (bool ok, bytes memory r) = token.staticcall(abi.encodeWithSignature("decimals()"));
        uint256 d = ok && r.length == 32 ? abi.decode(r, (uint256)) : 18;
        return d > 36 ? 18 : d;
    }

    /// access-control-admin: no attacker account holds DEFAULT_ADMIN_ROLE (0x00) on any AccessControl contract.
    function _qRolesHold() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (!qHasRoles[qProtocol[i]]) continue;
            for (uint256 j = 0; j < qAttackers.length; j++) {
                (bool ok, bytes memory r) = qProtocol[i].staticcall(
                    abi.encodeWithSignature("hasRole(bytes32,address)", bytes32(0), qAttackers[j])
                );
                if (ok && r.length == 32 && abi.decode(r, (bool))) return false;
            }
        }
        return true;
    }

    function _qKHolds() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitK[qProtocol[i]] != 0 && _qK(qProtocol[i]) < qInitK[qProtocol[i]]) return false;
        }
        return true;
    }

    /// Address arguments of symbolic steps: attackers, fixture contracts, fixture accounts, zero, a fresh address.
    function _qPool(uint256 i) internal view returns (address) {
        uint256 n = 2 + qProtocol.length + qBystanders.length;
        i = i % (n + 2);
        if (i == 0) return qAttacker;
        if (i == 1) return qAttackerContract;
        if (i < 2 + qProtocol.length) return qProtocol[i - 2];
        if (i < n) return qBystanders[i - 2 - qProtocol.length];
        if (i == n) return address(0);
        return address(uint160(uint256(keccak256("qedra-fresh"))));
    }

    function _qOrigin(uint256 o, address sender) internal view returns (address) {
        return o < qBystanders.length ? qBystanders[o] : sender;
    }

    // ---- applicability (a template that does not apply is reported as such, never as passing) ---------------

    function _qAnyOwner() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitOwner[qProtocol[i]] != address(0)) return true;
        }
        return false;
    }

    function _qAnyProxy() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitImpl[qProtocol[i]] != bytes32(0)) return true;
        }
        return false;
    }

    function _qAnyPair() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qInitK[qProtocol[i]] != 0) return true;
        }
        return false;
    }

    function _qAnyLender() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            for (uint256 j = 1; j < qAssets.length; j++) {
                if (qInitFlash[qProtocol[i]][qAssets[j]]) return true;
            }
        }
        return false;
    }

    function _qAnyVault() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qVaultAsset[qProtocol[i]] != address(0)) return true;
        }
        return false;
    }

    function _qAnyRoles() internal view returns (bool) {
        for (uint256 i = 0; i < qProtocol.length; i++) {
            if (qHasRoles[qProtocol[i]]) return true;
        }
        return false;
    }

    function _qAnyValue() internal view returns (bool) {
        address[] memory all = _qTracked();
        for (uint256 i = 0; i < all.length; i++) {
            if (_qInMem(qAttackers, all[i])) continue;
            for (uint256 j = 0; j < qAssets.length; j++) {
                if (qInit[all[i]][qAssets[j]] > 0) return true;
            }
        }
        return false;
    }
}
