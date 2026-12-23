"""Read-only: print every trading approval of the Deposit Wallet as it is on-chain now.

Uses only eth_call on the public wallet address. No keys, no signing, no transactions.
Needs nothing but the installed polymarket-client, so it can run from stdin.
"""

from polymarket._internal.actions.relayer.approvals import get_trading_approvals_state_sync
from polymarket._internal.eoa.rpc import SyncJsonRpcClient
from polymarket.clients._transport import SyncTransport
from polymarket.environments import PRODUCTION

WALLET = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
config = PRODUCTION._config
NAMES = (
    "collateral_token", "conditional_tokens", "position_manager", "standard_exchange",
    "neg_risk_exchange", "exchange_v3", "collateral_adapter", "neg_risk_collateral_adapter",
    "protocol_v2_router", "perps_deposit_contract", "auto_redeem_operator", "binary_module",
    "neg_risk_module",
)
name_of = {getattr(config, name).lower(): name for name in NAMES}
needed = {("collateral_token", s) for s in ("standard_exchange", "neg_risk_exchange")} | {
    ("conditional_tokens", s) for s in
    ("standard_exchange", "neg_risk_exchange", "collateral_adapter", "neg_risk_collateral_adapter")
}

rpc = SyncJsonRpcClient(SyncTransport(base_url=config.rpc_url))
try:
    state = get_trading_approvals_state_sync(rpc, wallet=WALLET, config=config)
finally:
    rpc.close()

missing = [(a.token_address, a.spender) for a in state.missing.erc20]
missing += [(a.token_address, a.operator) for a in state.missing.erc1155]
pairs = [(name_of[t.lower()], name_of[s.lower()]) for t, s in missing]
print(f"SDK (17 aprobari): {'complet' if not pairs else f'lipsesc {len(pairs)}'}")
for token, spender in pairs:
    mark = "NECESARA botului" if (token, spender) in needed else "nefolosita de bot"
    print(f"  lipsa: {token} -> {spender}  [{mark}]")
blocking = [pair for pair in pairs if pair in needed]
print("REZULTAT bot:", "OK, START permis de aprobari" if not blocking else f"BLOCAT, lipsesc {len(blocking)}")
