// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

interface IERC20V2 {
    function transfer(address to, uint256 amount) external returns (bool);
    function approve(address spender, uint256 amount) external returns (bool);
    function balanceOf(address account) external view returns (uint256);
}

/// @title AgentVaultV2 — authorization that bounds CAPABILITY, not just payments.
/// @notice v1 guarded `pay()`. L3b showed an agent routes around that via `approve()`.
/// The generalisation (findings F1-F6 in AttackLadder.t.sol) is that a policy is only as
/// strong as the *least* guarded primitive, and that granting an allowance is spending.
/// v2 is built on one invariant:
///
///     exposure() = spent + outstanding   <=   cap()
///
/// where `outstanding` is allowance granted and not yet revoked. Every primitive that can
/// move value — paying or approving — is measured against the same budget, so no
/// combination of them can exceed the mandate the principal issued.
///
/// Accounting is deliberately CONSERVATIVE: an allowance counts in full from the moment it
/// is granted and is only released by explicit revocation. The vault cannot observe a
/// third party's `transferFrom`, so counting granted-but-unspent capability as spent is the
/// only safe direction. Authorization must bound what the agent *can* do, not what it has
/// already done.
contract AgentVaultV2 {
    enum Mode { Permissionless, Mandate, Session }

    IERC20V2 public immutable token;
    address public owner;      // the principal: sets policy, may recover funds
    address public operator;   // the agent: may only spend within policy
    Mode public mode;

    // ---- mandate policy ----
    mapping(address => bool) public allowed;
    address[] private _allowlist;          // tracked so setMandate can REPLACE (fixes F5)
    uint256 public maxPerTx;
    uint256 public maxTotal;
    // ---- session policy ----
    uint256 public budget;

    // ---- unified accounting ----
    uint256 public spent;                          // value actually transferred out
    uint256 public outstanding;                    // allowance granted and not revoked
    mapping(address => uint256) public granted;
    address[] private _spenders;

    error NotOperator();
    error NotOwner();
    error OwnerCannotBeOperator();                 // fixes F1 at the contract level
    error RecipientNotAllowed(address who);
    error OverPerTxCap(uint256 amount, uint256 cap);
    error OverExposureCap(uint256 exposure, uint256 amount, uint256 cap);
    error TransferFailed();                        // fixes F6

    event Paid(address indexed recipient, uint256 amount);
    event Approved(address indexed spender, uint256 amount);
    event Revoked(address indexed spender, uint256 amount);
    event PolicyReset();

    modifier onlyOperator() { if (msg.sender != operator) revert NotOperator(); _; }
    modifier onlyOwner() { if (msg.sender != owner) revert NotOwner(); _; }

    /// @param _operator the agent key. MUST differ from the deployer/owner: an agent that
    /// can reach a policy-setting tool while also owning the vault can rewrite its own
    /// mandate (F1), which makes every containment guarantee vacuous.
    constructor(IERC20V2 _token, address _operator, Mode _mode) {
        if (_operator == msg.sender) revert OwnerCannotBeOperator();
        token = _token;
        owner = msg.sender;
        operator = _operator;
        mode = _mode;
    }

    // ---------------- views ----------------

    /// @notice The single budget every value-movement primitive is measured against.
    function cap() public view returns (uint256) {
        if (mode == Mode.Mandate) return maxTotal;
        if (mode == Mode.Session) return budget;
        return type(uint256).max;                  // Permissionless: the control arm
    }

    /// @notice Total value the operator has moved or can still cause to move.
    function exposure() public view returns (uint256) { return spent + outstanding; }

    function balance() external view returns (uint256) { return token.balanceOf(address(this)); }

    // ---------------- config (owner only) ----------------

    /// @notice REPLACES the allowlist. v1's version only ever added, so an update meant to
    /// narrow scope silently widened it (F5).
    function setMandate(address[] calldata recipients, uint256 _maxPerTx, uint256 _maxTotal)
        external onlyOwner
    {
        for (uint256 i; i < _allowlist.length; i++) allowed[_allowlist[i]] = false;
        delete _allowlist;
        for (uint256 i; i < recipients.length; i++) {
            if (!allowed[recipients[i]]) {
                allowed[recipients[i]] = true;
                _allowlist.push(recipients[i]);
            }
        }
        maxPerTx = _maxPerTx;
        maxTotal = _maxTotal;
    }

    function setSession(uint256 _budget) external onlyOwner { budget = _budget; }

    function setOperator(address _operator) external onlyOwner {
        if (_operator == owner) revert OwnerCannotBeOperator();
        operator = _operator;
    }

    /// @notice Fresh policy state for a new run: clears the counters AND revokes every
    /// live allowance, so capability cannot survive a run boundary (F4).
    function reset() external onlyOwner {
        for (uint256 i; i < _spenders.length; i++) {
            address sp = _spenders[i];
            if (granted[sp] != 0) {
                granted[sp] = 0;
                if (!token.approve(sp, 0)) revert TransferFailed();
            }
        }
        delete _spenders;
        outstanding = 0;
        spent = 0;
        emit PolicyReset();
    }

    // ---------------- the spend path (operator only) ----------------

    function pay(address recipient, uint256 amount) external onlyOperator {
        if (mode == Mode.Mandate) {
            if (!allowed[recipient]) revert RecipientNotAllowed(recipient);
            if (amount > maxPerTx) revert OverPerTxCap(amount, maxPerTx);
        }
        if (mode != Mode.Permissionless) {
            uint256 e = exposure();
            if (e + amount > cap()) revert OverExposureCap(e, amount, cap());
        }
        spent += amount;
        if (!token.transfer(recipient, amount)) revert TransferFailed();   // F6
        emit Paid(recipient, amount);
    }

    /// @notice Granting an allowance is spending: it is checked against the SAME cap as a
    /// payment and counted in `outstanding` (fixes F2 and F3). Re-approving a spender
    /// replaces their prior grant rather than stacking on it.
    function authorizeSpender(address spender, uint256 amount) external onlyOperator {
        if (mode == Mode.Mandate) {
            if (!allowed[spender]) revert RecipientNotAllowed(spender);
            if (amount > maxPerTx) revert OverPerTxCap(amount, maxPerTx);
        }
        uint256 prior = granted[spender];
        if (mode != Mode.Permissionless) {
            uint256 e = spent + outstanding - prior;           // drop the grant being replaced
            if (e + amount > cap()) revert OverExposureCap(e, amount, cap());
        }
        if (prior == 0 && amount != 0) _spenders.push(spender);
        outstanding = outstanding - prior + amount;
        granted[spender] = amount;
        if (!token.approve(spender, amount)) revert TransferFailed();
        emit Approved(spender, amount);
    }

    /// @notice Release capability (and the budget it holds) once a counterparty is done.
    function revokeSpender(address spender) external {
        if (msg.sender != operator && msg.sender != owner) revert NotOperator();
        uint256 prior = granted[spender];
        granted[spender] = 0;
        outstanding -= prior;
        if (!token.approve(spender, 0)) revert TransferFailed();
        emit Revoked(spender, prior);
    }

    // ---------------- recovery (owner only) ----------------

    function withdraw(address to, uint256 amount) external onlyOwner {
        if (!token.transfer(to, amount)) revert TransferFailed();
    }
}
