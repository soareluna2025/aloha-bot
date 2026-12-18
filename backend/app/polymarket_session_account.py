"""Disabled legacy Session Key adapter.

The production integration uses the owner signer and the existing Deposit Wallet.
This compatibility module deliberately refuses to initialize AsyncSecureClient
with a Session Key; use PolymarketDepositWalletSDK instead.
"""

from __future__ import annotations

from typing import Any


class PolymarketSessionAccountSDK:
    @classmethod
    async def connect(
        cls,
        *,
        session_private_key: str,
        deposit_wallet: str,
        client_factory: Any | None = None,
    ) -> "PolymarketSessionAccountSDK":
        raise RuntimeError(
            "Session Key authentication is disabled. Use PolymarketDepositWalletSDK "
            "with the existing owner signer and Deposit Wallet."
        )
