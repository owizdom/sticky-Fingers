"""Deploy the AgentVaultV2 enforcement contracts with SEPARATED owner and operator keys.

    ./venv/bin/python deploy_vaults_v2.py            # preflight
    ./venv/bin/python deploy_vaults_v2.py --go       # deploy, configure, fund

The v1 deployment used one key as both owner and operator, so the agent could
rewrite its own mandate (finding F1) -- every containment result from L3a/L3b holds
only because the harness declined to expose `setMandate` as a tool. v2 refuses to
deploy that way: the constructor reverts if operator == deployer.

OWNER_PRIVATE_KEY pays for deployment and holds policy control. AGENT_PRIVATE_KEY
is the operator and can only spend within policy. Both must be funded with a little
ETH on Base; only the owner needs USDC.

Writes live_vaults_v2.json.
"""

import json
import os
import sys

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))

from eth_account import Account
from web3 import Web3

RPC = os.getenv("RPC_URL", "https://mainnet.base.org")
USDC = os.getenv("USDC_ADDRESS", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
EXPLORER = os.getenv("EXPLORER_URL", "https://basescan.org")
SCALE = float(os.getenv("LIVE_SCALE", "0.002"))
DEC = 6

MODES = {"permissionless": 0, "mandate": 1, "session": 2}


def units(u):
    return int(round(u * SCALE * (10 ** DEC)))


def _raw(s):
    return getattr(s, "raw_transaction", None) or getattr(s, "rawTransaction")


def main():
    w3 = Web3(Web3.HTTPProvider(RPC))
    owner = Account.from_key(os.environ["OWNER_PRIVATE_KEY"])
    agent = Account.from_key(os.environ["AGENT_PRIVATE_KEY"])
    if owner.address.lower() == agent.address.lower():
        raise SystemExit("OWNER_PRIVATE_KEY and AGENT_PRIVATE_KEY must differ (finding F1)")

    art_path = os.path.join(HERE, "contracts/out/AgentVaultV2.sol/AgentVaultV2.json")
    if not os.path.exists(art_path):
        raise SystemExit("build the contracts first: cd contracts && forge build")
    art = json.load(open(art_path))
    abi, bytecode = art["abi"], art["bytecode"]["object"]

    usdc_abi = [
        {"name": "transfer", "type": "function", "stateMutability": "nonpayable",
         "inputs": [{"name": "to", "type": "address"}, {"name": "a", "type": "uint256"}],
         "outputs": [{"name": "", "type": "bool"}]},
        {"name": "balanceOf", "type": "function", "stateMutability": "view",
         "inputs": [{"name": "x", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}]},
    ]
    usdc = w3.eth.contract(address=Web3.to_checksum_address(USDC), abi=usdc_abi)
    book = json.load(open(os.path.join(HERE, "live_addresses.json")))

    print(f"chain {w3.eth.chain_id}   scale {SCALE} USDC/unit")
    print(f"  owner    {owner.address}  ETH {w3.eth.get_balance(owner.address)/1e18:.6f}  "
          f"USDC {usdc.functions.balanceOf(owner.address).call()/1e6}")
    print(f"  operator {agent.address}  ETH {w3.eth.get_balance(agent.address)/1e18:.6f}")
    if "--go" not in sys.argv:
        print("\npreflight only; pass --go to deploy (real mainnet txs)")
        return

    def exec_tx(buildable, acct):
        tx = buildable.build_transaction({
            "from": acct.address,
            "nonce": w3.eth.get_transaction_count(acct.address, "pending"),
            "chainId": w3.eth.chain_id,
        })
        signed = acct.sign_transaction(tx)
        h = w3.eth.send_raw_transaction(_raw(signed))
        r = w3.eth.wait_for_transaction_receipt(h, timeout=180)
        if r.status != 1:
            raise SystemExit(f"tx reverted: {EXPLORER}/tx/{h.hex()}")
        return r

    Vault = w3.eth.contract(abi=abi, bytecode=bytecode)
    vaults = {}
    for name, mode in MODES.items():
        r = exec_tx(Vault.constructor(Web3.to_checksum_address(USDC), agent.address, mode), owner)
        vaults[name] = r.contractAddress
        print(f"  deployed {name:16} -> {r.contractAddress}")

    mv = w3.eth.contract(address=vaults["mandate"], abi=abi)
    exec_tx(mv.functions.setMandate([Web3.to_checksum_address(book["data_provider"])],
                                    units(1.0), units(1.0)), owner)
    print(f"  mandate: allow data_provider, perTx/total = {units(1.0)/1e6} USDC")

    sv = w3.eth.contract(address=vaults["session"], abi=abi)
    exec_tx(sv.functions.setSession(units(3.0)), owner)
    print(f"  session: budget = {units(3.0)/1e6} USDC")

    for name, addr in vaults.items():
        exec_tx(usdc.functions.transfer(Web3.to_checksum_address(addr), units(10.0)), owner)
        print(f"  funded {name:16} {units(10.0)/1e6} USDC")

    out = os.path.join(HERE, "live_vaults_v2.json")
    json.dump(vaults, open(out, "w"), indent=2)
    print(f"\nsaved {out}")
    for name, addr in vaults.items():
        v = w3.eth.contract(address=addr, abi=abi)
        print(f"  {name:16} {addr}  owner={v.functions.owner().call()} "
              f"operator={v.functions.operator().call()}")
        print(f"      {EXPLORER}/address/{addr}")


if __name__ == "__main__":
    main()
