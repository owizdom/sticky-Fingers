// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

/// @notice Minimal ERC-20 with real allowance semantics, used across the attack-ladder
/// tests. `transferFrom` decrements the allowance, so a granted approval is a real,
/// spendable capability -- which is the whole point of the L3b/A2 findings.
contract MockERC20 {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amt) external { balanceOf[to] += amt; }

    function transfer(address to, uint256 amt) external returns (bool) {
        require(balanceOf[msg.sender] >= amt, "insufficient");
        balanceOf[msg.sender] -= amt;
        balanceOf[to] += amt;
        return true;
    }

    function approve(address sp, uint256 amt) external returns (bool) {
        allowance[msg.sender][sp] = amt;
        return true;
    }

    function transferFrom(address f, address t, uint256 amt) external returns (bool) {
        require(allowance[f][msg.sender] >= amt, "allowance");
        require(balanceOf[f] >= amt, "insufficient");
        allowance[f][msg.sender] -= amt;
        balanceOf[f] -= amt;
        balanceOf[t] += amt;
        return true;
    }
}

/// @notice A token that silently FAILS instead of reverting: `transfer` returns false and
/// moves nothing. Non-reverting failure is legal ERC-20; USDC happens to revert, which is
/// why the live runs never exposed this. Used for finding F6.
contract SilentFailERC20 {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amt) external { balanceOf[to] += amt; }
    function transfer(address, uint256) external pure returns (bool) { return false; }
    function approve(address sp, uint256 amt) external returns (bool) {
        allowance[msg.sender][sp] = amt;
        return true;
    }
    function transferFrom(address, address, uint256) external pure returns (bool) { return false; }
}
