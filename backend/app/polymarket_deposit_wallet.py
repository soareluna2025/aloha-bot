"""Guarded read-only SDK access to the existing Polymarket Deposit Wallet.

The official SDK's AsyncSecureClient.create() calls wallet-readiness logic that
can deploy an undeployed Deposit Wallet. This adapter performs an explicit
read-only relayer preflight first and never calls create() unless deployment is
confirmed with the exact boolean value deployed=true.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import httpx
from eth_account import Account
from polymarket import ApiKeyCreds, AsyncSecureClient
from polymarket._internal.actions.relayer.calls import (
    MAX_UINT256,
    decode_erc1155_is_approved_for_all_result,
    decode_erc20_allowance_result,
    erc1155_is_approved_for_all_call,
    erc20_allowance_call,
)

from .polymarket_private_auth import (
    CLOB_BASE,
    PROFILE_WALLET_ADDRESS,
    SIGNER_ADDRESS,
    _l2_headers,
    load_credentials,
)
from .polymarket_secret_store import read_credential

RELAYER_BASE = "https://relayer-v2.polymarket.com"
OWNER_PRIVATE_KEY_CREDENTIAL = "polymarket-owner-private-key"
EXPECTED_WALLET_TYPE = "DEPOSIT_WALLET"
GEOBLOCK_URL = "https://polymarket.com/api/geoblock"
GEOBLOCK_TIMEOUT_SECONDS = 10.0
DEPLOYMENT_TIMEOUT_SECONDS = 10.0


async def fetch_geoblock_state(*, http_client_factory: Any | None = None) -> dict[str, Any]:
    """Check the server's outbound IP against Polymarket's official geoblock endpoint."""
    factory = http_client_factory or httpx.AsyncClient
    async with factory(timeout=GEOBLOCK_TIMEOUT_SECONDS) as client:
        response = await client.get(GEOBLOCK_URL)
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict) or type(payload.get("blocked")) is not bool:
        raise RuntimeError("Polymarket geoblock response is missing a boolean blocked field.")
    ip = payload.get("ip")
    country = payload.get("country")
    region = payload.get("region")
    if not isinstance(ip, str) or not ip.strip():
        raise RuntimeError("Polymarket geoblock response is missing the detected server IP.")
    if not isinstance(country, str) or len(country.strip()) != 2:
        raise RuntimeError("Polymarket geoblock response is missing the detected server country.")
    if region is not None and not isinstance(region, str):
        raise RuntimeError("Polymarket geoblock response contains an invalid region.")
    return {
        "blocked": payload["blocked"],
        "ip": ip.strip(),
        "country": country.strip().upper(),
        "region": region.strip() if isinstance(region, str) else None,
    }
CREDENTIALS_TIMEOUT_SECONDS = 10.0
RELAYER_KEY_ENV = "ALOHABOT_POLYMARKET_RELAYER_API_KEY"
RELAYER_ADDRESS_ENV = "ALOHABOT_POLYMARKET_RELAYER_API_KEY_ADDRESS"

LOGGER = logging.getLogger(__name__)
APPROVAL_RPC_ATTEMPTS = 3
APPROVAL_RPC_RETRY_SECONDS = 1.0

# Only the contracts used by Aloha-Bot's V1 BUY/SELL and CTF redemption flows.
REQUIRED_ERC20 = (
    ("collateral_token", "standard_exchange"),
    ("collateral_token", "neg_risk_exchange"),
)
REQUIRED_ERC1155 = (
    ("conditional_tokens", "standard_exchange"),
    ("conditional_tokens", "neg_risk_exchange"),
    ("conditional_tokens", "collateral_adapter"),
    ("conditional_tokens", "neg_risk_collateral_adapter"),
)


def relayer_api_key() -> Any | None:
    """Relayer API key for gasless redemption; None when it is not configured."""
    key = os.getenv(RELAYER_KEY_ENV, "").strip()
    address = os.getenv(RELAYER_ADDRESS_ENV, "").strip()
    if not key or not address:
        return None
    from polymarket.auth import RelayerApiKey

    return RelayerApiKey(key=key, address=address)


async def require_deposit_wallet_deployed(
    wallet_address: str,
    *,
    http_client_factory: Any | None = None,
) -> dict[str, Any]:
    """Return deployment metadata only when the relayer confirms deployed is true."""
    factory = http_client_factory or httpx.AsyncClient
    async with factory(timeout=DEPLOYMENT_TIMEOUT_SECONDS) as client:
        response = await client.get(
            f"{RELAYER_BASE}/deployed",
            params={"address": wallet_address, "type": "WALLET"},
        )
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict) or payload.get("deployed") is not True:
        raise RuntimeError(
            "Deposit Wallet deployment is not confirmed; AsyncSecureClient.create() was blocked."
        )
    return payload


async def require_saved_clob_credentials_active(
    *,
    credentials: dict[str, str],
    http_client_factory: Any | None = None,
) -> None:
    """Check the existing CLOB API key with a read-only authenticated endpoint."""
    if not isinstance(credentials, dict) or not all(
        isinstance(credentials.get(name), str) and credentials[name]
        for name in ("apiKey", "secret", "passphrase")
    ):
        raise RuntimeError("Saved CLOB credentials are incomplete.")
    request_path = "/auth/api-keys"
    timestamp = str(int(time.time()))
    headers = _l2_headers(credentials, "GET", request_path, timestamp)
    factory = http_client_factory or httpx.AsyncClient
    async with factory(timeout=CREDENTIALS_TIMEOUT_SECONDS) as client:
        response = await client.get(f"{CLOB_BASE}{request_path}", headers=headers)
        response.raise_for_status()
        payload = response.json()
    api_keys = payload.get("apiKeys") if isinstance(payload, dict) else None
    if not isinstance(api_keys, list) or credentials["apiKey"] not in api_keys:
        raise RuntimeError(
            "Saved CLOB API credentials are not confirmed active; SDK initialization was blocked."
        )


class PolymarketDepositWalletSDK:
    """Read-only authenticated view of the existing Deposit Wallet."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self.can_redeem = False

    @classmethod
    async def connect(
        cls,
        *,
        owner_private_key: str,
        wallet_address: str = PROFILE_WALLET_ADDRESS,
        credentials: dict[str, str],
        client_factory: Any | None = None,
        deployment_http_client_factory: Any | None = None,
        credentials_http_client_factory: Any | None = None,
    ) -> "PolymarketDepositWalletSDK":
        if not isinstance(owner_private_key, str) or not owner_private_key:
            raise ValueError("The owner private key is required.")
        if not isinstance(wallet_address, str) or wallet_address.casefold() != PROFILE_WALLET_ADDRESS.casefold():
            raise RuntimeError("The requested wallet does not match the configured Deposit Wallet.")
        try:
            derived_signer = Account.from_key(owner_private_key).address
        except (TypeError, ValueError):
            raise RuntimeError("The owner private key is invalid.") from None
        if derived_signer.casefold() != SIGNER_ADDRESS.casefold():
            raise RuntimeError("The owner key does not match the configured signer.")
        if not isinstance(credentials, dict):
            raise RuntimeError("Saved CLOB credentials are not available.")

        # Mandatory preflight: no SDK construction occurs before this succeeds.
        await require_deposit_wallet_deployed(
            wallet_address,
            http_client_factory=deployment_http_client_factory,
        )
        await require_saved_clob_credentials_active(
            credentials=credentials,
            http_client_factory=credentials_http_client_factory,
        )
        try:
            sdk_credentials = ApiKeyCreds.model_validate({
                "apiKey": credentials["apiKey"],
                "secret": credentials["secret"],
                "passphrase": credentials["passphrase"],
            })
        except Exception:
            raise RuntimeError("Saved CLOB credentials have an invalid SDK format.") from None

        factory = client_factory or AsyncSecureClient
        extra: dict[str, Any] = {}
        relayer_key = relayer_api_key()
        if relayer_key is not None:
            extra["api_key"] = relayer_key
        client = await factory.create(
            private_key=owner_private_key,
            wallet=wallet_address,
            credentials=sdk_credentials,
            **extra,
        )

        try:
            actual_signer = str(client.signer)
            actual_wallet = str(client.wallet)
            actual_wallet_type = str(client.wallet_type)
            identity_matches = (
                actual_signer.casefold() == SIGNER_ADDRESS.casefold()
                and actual_wallet.casefold() == wallet_address.casefold()
                and actual_wallet_type == EXPECTED_WALLET_TYPE
            )
        except Exception:
            identity_matches = False
        if not identity_matches:
            try:
                await client.close()
            except Exception:
                pass
            raise RuntimeError(
                "SDK identity does not match the configured signer and Deposit Wallet."
            )
        wrapper = cls(client)
        wrapper.can_redeem = relayer_key is not None
        return wrapper

    @classmethod
    async def connect_from_server_credentials(
        cls,
        *,
        client_factory: Any | None = None,
        deployment_http_client_factory: Any | None = None,
        credentials_http_client_factory: Any | None = None,
    ) -> "PolymarketDepositWalletSDK":
        """Load the owner key from systemd credentials and CLOB creds from encrypted storage."""
        owner_private_key = read_credential(OWNER_PRIVATE_KEY_CREDENTIAL)
        if owner_private_key is None:
            raise RuntimeError("The owner private key systemd credential is not configured.")
        credentials = load_credentials()
        if credentials is None:
            raise RuntimeError("Saved encrypted CLOB credentials are not available.")
        return await cls.connect(
            owner_private_key=owner_private_key,
            wallet_address=PROFILE_WALLET_ADDRESS,
            credentials=credentials,
            client_factory=client_factory,
            deployment_http_client_factory=deployment_http_client_factory,
            credentials_http_client_factory=credentials_http_client_factory,
        )

    @property
    def signer_address(self) -> str:
        return str(self._client.signer)

    @property
    def wallet_address(self) -> str:
        return str(self._client.wallet)

    @property
    def wallet_type(self) -> str:
        return str(self._client.wallet_type)

    async def get_collateral_balance_allowance(self) -> Any:
        return await self._client.get_balance_allowance(asset_type="COLLATERAL")

    def list_positions(self, **filters: Any) -> Any:
        return self._client.list_positions(**filters)

    def list_wallet_open_orders(self, **filters: Any) -> Any:
        return self._client.list_wallet_open_orders(**filters)

    def list_activity(self, **filters: Any) -> Any:
        return self._client.list_activity(**filters)

    def list_wallet_trades(self, **filters: Any) -> Any:
        return self._client.list_trades(user=self.wallet_address, **filters)

    def list_account_trades(self, **filters: Any) -> Any:
        return self._client.list_account_trades(**filters)

    async def _collect(self, paginator: Any) -> list[Any]:
        """Collect every SDK cursor page; never silently truncate wallet state."""
        items: list[Any] = []
        async for item in paginator.iter_items():
            items.append(item)
        return items

    async def list_positions_all(self) -> list[Any]:
        return await self._collect(
            self._client.list_positions(user=self.wallet_address, full_history=True)
        )

    async def list_wallet_open_orders_all(self) -> list[Any]:
        return await self._collect(self._client.list_wallet_open_orders())

    async def list_account_trades_all(self, *, asset_id: str | None = None,
                                      market: str | None = None,
                                      after: str | None = None) -> list[Any]:
        return await self._collect(
            self._client.list_account_trades(asset_id=asset_id, market=market, after=after)
        )

    async def list_activity_all(self) -> list[Any]:
        return await self._collect(self._client.list_activity(user=self.wallet_address, full_history=True))

    async def list_recent_activity(self, limit: int = 50) -> list[Any]:
        """Newest activity only, for the dashboard; stops early instead of reading the full history."""
        items: list[Any] = []
        async for item in self._client.list_activity(user=self.wallet_address, full_history=True).iter_items():
            items.append(item)
            if len(items) >= limit:
                break
        return items

    async def get_user_pnl(self) -> Any:
        """Cumulative wallet PnL as Polymarket computes it, one point per day."""
        return await self._client.get_user_pnl(
            user=self.wallet_address, interval="all", fidelity="1d",
        )

    async def get_trading_approvals_state(self) -> dict[str, Any]:
        """Read only Aloha-Bot's required V1 approvals directly from Polygon RPC.

        This performs six eth_call reads (two ERC20 allowances and four ERC1155
        operator checks). It never asks the SDK's global 17-approval helper and
        never creates or submits approval transactions.
        """
        context = self._client._ctx
        config = context.environment_config
        erc20_checks = [
            (
                token_name,
                spender_name,
                erc20_allowance_call(
                    token_address=getattr(config, token_name),
                    owner=self.wallet_address,
                    spender=getattr(config, spender_name),
                ),
            )
            for token_name, spender_name in REQUIRED_ERC20
        ]
        erc1155_checks = [
            (
                token_name,
                operator_name,
                erc1155_is_approved_for_all_call(
                    token_address=getattr(config, token_name),
                    owner=self.wallet_address,
                    operator=getattr(config, operator_name),
                ),
            )
            for token_name, operator_name in REQUIRED_ERC1155
        ]
        checks = [*erc20_checks, *erc1155_checks]
        requests = [(str(call.to), str(call.data)) for _, _, call in checks]

        for attempt in range(1, APPROVAL_RPC_ATTEMPTS + 1):
            try:
                results = await context.rpc.eth_call_batch(requests)
                break
            except Exception as exc:
                if attempt == APPROVAL_RPC_ATTEMPTS:
                    raise
                LOGGER.warning(
                    "Targeted on-chain approval read failed (%s); retrying",
                    type(exc).__name__,
                )
                await asyncio.sleep(APPROVAL_RPC_RETRY_SECONDS * attempt)

        if not isinstance(results, (list, tuple)) or len(results) != len(checks):
            raise RuntimeError(
                "Polygon RPC returned an incomplete targeted approval response."
            )

        missing: list[str] = []
        erc20_count = len(erc20_checks)
        for (token_name, spender_name, _), result in zip(
            erc20_checks, results[:erc20_count], strict=True
        ):
            if decode_erc20_allowance_result(result) < MAX_UINT256:
                missing.append(f"{token_name}->{spender_name}")
        for (token_name, operator_name, _), result in zip(
            erc1155_checks, results[erc20_count:], strict=True
        ):
            if not decode_erc1155_is_approved_for_all_result(result):
                missing.append(f"{token_name}->{operator_name}")

        return {
            "is_fully_approved": not missing,
            "missing": missing,
            "source": "rpc_targeted",
            "checked": len(checks),
        }

    # Read-only market data through the same authenticated client (no public endpoints).
    def get_sports(self, **filters: Any) -> Any:
        return self._client.get_sports(**filters)

    def list_events(self, **filters: Any) -> Any:
        return self._client.list_events(**filters)

    async def get_market(self, **kwargs: Any) -> Any:
        """Keyword-only like the SDK: id=..., slug=... or url=..."""
        return await self._client.get_market(**kwargs)

    async def get_order_book(self, **kwargs: Any) -> Any:
        """Keyword-only like the SDK: asset_id=... (or token_id=...)."""
        return await self._client.get_order_book(**kwargs)

    async def get_closed_only_mode(self) -> bool:
        value = await self._client.get_closed_only_mode()
        if not isinstance(value, bool):
            raise RuntimeError("Polymarket closed-only mode response is not a confirmed boolean")
        return value

    async def create_market_order(self, **kwargs: Any) -> Any:
        """Sign an order only. Posting is a separate explicit operation."""
        return await self._client.create_market_order(**kwargs)

    async def create_limit_order(self, **kwargs: Any) -> Any:
        """Sign a limit order only. Posting is a separate explicit operation."""
        return await self._client.create_limit_order(**kwargs)

    async def post_order(self, signed_order: Any) -> Any:
        return await self._client.post_order(signed_order)

    async def get_order(self, order_id: str) -> Any:
        return await self._client.get_order(order_id=order_id)

    async def cancel_wallet_orders(self, order_ids: list[str]) -> Any:
        return await self._client.cancel_wallet_orders(order_ids=order_ids)

    async def redeem_positions(self, *, condition_id: str) -> Any:
        """Submit the SDK's official redemption transaction for a resolved market."""
        handle = await self._client.redeem_positions(
            condition_id=condition_id,
            metadata="Aloha-Bot redeem resolved Over 0.5 YES position",
        )
        return await handle.wait()

    async def close(self) -> None:
        await self._client.close()
