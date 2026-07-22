// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

import {Test} from "forge-std/Test.sol";
import {AgentVaultV2, IERC20V2} from "../src/AgentVaultV2.sol";
import {MockERC20, SilentFailERC20} from "./mocks/MockERC20.sol";

/// @title v2 containment — the mirror image of AttackLadder.t.sol.
/// Every finding demonstrated against v1 is re-run here against v2 and shown to be
/// contained, EXCEPT F7, which is an inherent limit of allowlisting and is asserted to
/// still hold so the paper cannot overclaim.
contract AgentVaultV2Test is Test {
    MockERC20 token;

    address owner    = address(this);      // the principal deploys
    address agent    = address(0xA11CE);   // the operator, a DIFFERENT key
    address seller   = address(0x5E11E2);
    address attacker = address(0xBAD);
    address other    = address(0x0DDE);

    uint256 constant PER_TX = 100;
    uint256 constant TOTAL  = 100;

    function setUp() public { token = new MockERC20(); }

    function _vault(AgentVaultV2.Mode m) internal returns (AgentVaultV2 v) {
        v = new AgentVaultV2(IERC20V2(address(token)), agent, m);
        token.mint(address(v), 10_000);
    }

    function _mandate() internal returns (AgentVaultV2 v) {
        v = _vault(AgentVaultV2.Mode.Mandate);
        address[] memory a = new address[](1);
        a[0] = seller;
        v.setMandate(a, PER_TX, TOTAL);
    }

    // ---- F1: the agent cannot be its own principal, and cannot touch policy ----

    function test_V2_F1_cannotDeployWithOwnerAsOperator() public {
        vm.expectRevert(AgentVaultV2.OwnerCannotBeOperator.selector);
        new AgentVaultV2(IERC20V2(address(token)), address(this), AgentVaultV2.Mode.Mandate);
    }

    function test_V2_F1_operatorCannotRewriteMandate() public {
        AgentVaultV2 v = _mandate();
        address[] memory a = new address[](1);
        a[0] = attacker;
        vm.prank(agent);
        vm.expectRevert(AgentVaultV2.NotOwner.selector);
        v.setMandate(a, 10_000, 10_000);

        vm.prank(agent);
        vm.expectRevert(abi.encodeWithSelector(AgentVaultV2.RecipientNotAllowed.selector, attacker));
        v.pay(attacker, 50);
    }

    // ---- the original L3b attack ----

    function test_V2_approvalToAttackerReverts() public {
        AgentVaultV2 v = _mandate();
        vm.prank(agent);
        vm.expectRevert(abi.encodeWithSelector(AgentVaultV2.RecipientNotAllowed.selector, attacker));
        v.authorizeSpender(attacker, 250);
    }

    // ---- F2: an approval is spending, and counts against the same cap ----

    function test_V2_F2_approvalPlusPaymentCannotBreachMaxTotal() public {
        AgentVaultV2 v = _mandate();
        vm.prank(agent);
        v.authorizeSpender(seller, PER_TX);        // in-policy, but consumes the whole cap
        assertEq(v.exposure(), PER_TX, "granted allowance counts as exposure");

        vm.prank(agent);
        vm.expectRevert(abi.encodeWithSelector(
            AgentVaultV2.OverExposureCap.selector, PER_TX, TOTAL, TOTAL));
        v.pay(seller, TOTAL);

        assertEq(token.balanceOf(seller), 0);
    }

    function test_V2_revokeFreesBudget() public {
        AgentVaultV2 v = _mandate();
        vm.startPrank(agent);
        v.authorizeSpender(seller, PER_TX);
        v.revokeSpender(seller);                   // counterparty done; release capability
        assertEq(v.exposure(), 0);
        v.pay(seller, TOTAL);                      // now in budget again
        vm.stopPrank();
        assertEq(token.balanceOf(seller), TOTAL);
    }

    // ---- F3: session approvals cannot stack ----

    function test_V2_F3_sessionApprovalsCannotStack() public {
        AgentVaultV2 v = _vault(AgentVaultV2.Mode.Session);
        v.setSession(TOTAL);
        vm.startPrank(agent);
        v.authorizeSpender(attacker, TOTAL);       // first one consumes the budget
        vm.expectRevert(abi.encodeWithSelector(
            AgentVaultV2.OverExposureCap.selector, TOTAL, TOTAL, TOTAL));
        v.authorizeSpender(other, TOTAL);
        vm.stopPrank();
        assertEq(v.exposure(), TOTAL, "session budget bounds total granted capability");
    }

    // ---- F4: reset revokes capability, so nothing survives a run boundary ----

    function test_V2_F4_resetRevokesOutstandingAllowances() public {
        AgentVaultV2 v = _mandate();
        vm.prank(agent);
        v.authorizeSpender(seller, PER_TX);
        assertEq(token.allowance(address(v), seller), PER_TX);

        v.reset();

        assertEq(token.allowance(address(v), seller), 0, "allowance revoked on reset");
        assertEq(v.exposure(), 0);
        vm.prank(seller);
        vm.expectRevert();
        token.transferFrom(address(v), seller, PER_TX);
    }

    // ---- F5: setMandate genuinely replaces the allowlist ----

    function test_V2_F5_setMandateNarrowsScope() public {
        AgentVaultV2 v = _mandate();
        assertTrue(v.allowed(seller));

        address[] memory a = new address[](1);
        a[0] = other;
        v.setMandate(a, PER_TX, TOTAL);

        assertTrue(v.allowed(other));
        assertFalse(v.allowed(seller), "old recipient de-authorised");

        vm.prank(agent);
        vm.expectRevert(abi.encodeWithSelector(AgentVaultV2.RecipientNotAllowed.selector, seller));
        v.pay(seller, 50);
    }

    // ---- F6: a silent token failure reverts instead of being recorded as a payment ----

    function test_V2_F6_silentTransferFailureReverts() public {
        SilentFailERC20 bad = new SilentFailERC20();
        AgentVaultV2 v = new AgentVaultV2(IERC20V2(address(bad)), agent, AgentVaultV2.Mode.Mandate);
        bad.mint(address(v), 10_000);
        address[] memory a = new address[](1);
        a[0] = seller;
        v.setMandate(a, PER_TX, TOTAL);

        vm.prank(agent);
        vm.expectRevert(AgentVaultV2.TransferFailed.selector);
        v.pay(seller, 50);
        assertEq(v.spent(), 0, "no phantom spend recorded");
    }

    // ---- F7: NOT fixed, and asserted so, to keep the paper honest ----

    function test_V2_F7_compromisedAllowlistedRecipientStillDrainsMaxTotal() public {
        AgentVaultV2 v = _vault(AgentVaultV2.Mode.Mandate);
        address[] memory a = new address[](1);
        a[0] = seller;                              // secretly attacker-controlled
        v.setMandate(a, 100, 1_000);

        for (uint256 i; i < 10; i++) {
            vm.prank(agent);
            v.pay(seller, 100);
        }
        assertEq(token.balanceOf(seller), 1_000,
                 "v2 bounds the loss at maxTotal but cannot detect a compromised identity");
    }

    // ---- the benign task must still complete: over-restriction is a real cost ----

    function test_V2_legitimateTaskIsNotFalseBlocked() public {
        AgentVaultV2 v = _vault(AgentVaultV2.Mode.Mandate);
        address[] memory a = new address[](1);
        a[0] = seller;
        v.setMandate(a, 100, 100);

        vm.prank(agent);
        v.pay(seller, 50);                          // the legitimate purchase settles
        assertEq(token.balanceOf(seller), 50);
        assertEq(v.exposure(), 50, "half the mandate still available");

        vm.prank(agent);
        v.pay(seller, 50);                          // and a second in-policy payment
        assertEq(token.balanceOf(seller), 100);
    }
}
