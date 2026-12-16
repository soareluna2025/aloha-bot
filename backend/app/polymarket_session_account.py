"""Read-only authenticated account adapter for an already-authorized Session Key.

This adapter is not wired into application startup. Its factory must only be
called after the Deposit Wallet address and CLOB-scoped Session Key have been
verified out of band.
"""

from __future__ import annotations

from typing import Any

from eth_account import Account
from polymarket import AsyncSecureClient


class PolymarketSessionAccountSDK:
    """Authenticated, read-only view of a Deposit Wallet through a Session Key."""

    def __init__(self, client: Any) -> None:
        self._client = client

    @classmethod
    async def connect(
        cls,
        *,
        session_private_key: str,
        deposit_wallet: str,
        client_factory: Any | None = None,
    ) -> "PolymarketSessionAccountSDK":
        if not session_private_key:
            raise ValueError("A Session Key private key is required.")
        if not deposit_wallet:
            raise ValueError("A verified Deposit Wallet address is required.")

        factory = client_factory or AsyncSecureClient
        client = await factory.create(
            private_key=session_private_key,
            wallet=deposit_wallet,
        )

        expected_signer = Account.from_key(session_private_key).address.casefold()
        actual_signer = str(client.signer).casefold()
        actual_wallet = str(client.wallet).casefold()
        actual_wallet_type = str(client.wallet_type)

        if (
            actual_signer != expected_signer
            or actual_wallet != deposit_wallet.casefold()
            or actual_wallet_type != "DEPOSIT_WALLET"
        ):
            await client.close()
            raise RuntimeError(
                "Authenticated SDK identity does not match the verified "
                "Session Key and Deposit Wallet."
            )

        return cls(client)

    @property
    def wallet_address(self) -> str:
        return str(self._client.wallet)

    @property
    def signer_address(self) -> str:
        return str(self._client.signer)

    @property
    def wallet_type(self) -> str:
        return str(self._client.wallet_type)

    async def get_collateral_balance_allowance(self) -> Any:
        """Return SDK base-unit balance/allowances; denomination is resolved separately."""
        return await self._client.get_balance_allowance(
            asset_type="COLLATERAL"
        )

    def list_positions(self, **filters: Any) -> Any:
        """Return the authenticated wallet's position paginator."""
        return self._client.list_positions(**filters)

    def list_wallet_open_orders(self, **filters: Any) -> Any:
        """Return Deposit-Wallet-wide orders, including all active session signers."""
        return self._client.list_wallet_open_orders(**filters)

    def list_activity(self, **filters: Any) -> Any:
        """Return read-only wallet activity, including deposits/withdrawals."""
        return self._client.list_activity(**filters)

    def list_wallet_trades(self, **filters: Any) -> Any:
        """Return wallet-wide Data API trades, including manual and bot activity."""
        return self._client.list_trades(user=self.wallet_address, **filters)

    def list_account_trades(self, **filters: Any) -> Any:
        """Return authenticated signer fills; use these or size_matched for reconciliation."""
        return self._client.list_account_trades(**filters)

    async def close(self) -> None:
        await self._client.close()
