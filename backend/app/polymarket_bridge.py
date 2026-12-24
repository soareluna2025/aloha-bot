"""Polymarket Bridge: the public endpoints used to withdraw pUSD as native USDC on Polygon.

These calls never move money: they list assets, return a bridge address and report status.
The only money movement is the pUSD transfer made by withdrawal.py.
"""
from __future__ import annotations

import re
from typing import Any

BRIDGE_BASE = "https://bridge.polymarket.com"
POLYGON_CHAIN_ID = "137"
PUSD_TOKEN = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
NATIVE_USDC_TOKEN = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
TIMEOUT_SECONDS = 20.0

_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")


def is_address(value: Any) -> bool:
    return isinstance(value, str) and bool(_ADDRESS.fullmatch(value)) and int(value, 16) != 0


async def _request(method: str, path: str, *, body: dict | None = None,
                   http_client_factory: Any | None = None) -> Any:
    if http_client_factory is None:
        import httpx

        http_client_factory = httpx.AsyncClient
    async with http_client_factory(timeout=TIMEOUT_SECONDS) as client:
        if method == "POST":
            response = await client.post(BRIDGE_BASE + path, json=body)
        else:
            response = await client.get(BRIDGE_BASE + path)
        response.raise_for_status()
        return response.json()


async def usdc_minimum_usd(*, http_client_factory: Any | None = None) -> Any:
    """Bridge minimum for native USDC on Polygon; raises when the Bridge does not list it."""
    payload = await _request("GET", "/supported-assets", http_client_factory=http_client_factory)
    for asset in payload.get("supportedAssets") or []:
        token = asset.get("token") or {}
        if (str(asset.get("chainId")) == POLYGON_CHAIN_ID
                and str(token.get("address", "")).casefold() == NATIVE_USDC_TOKEN.casefold()):
            return asset.get("minCheckoutUsd")
    raise RuntimeError("Bridge nu listează USDC nativ pe Polygon.")


async def withdrawal_address(wallet: str, recipient: str, *,
                             http_client_factory: Any | None = None) -> str:
    """EVM bridge address that turns pUSD sent to it into USDC at `recipient`."""
    payload = await _request("POST", "/withdraw", body={
        "address": wallet, "toChainId": POLYGON_CHAIN_ID,
        "toTokenAddress": NATIVE_USDC_TOKEN, "recipientAddr": recipient,
    }, http_client_factory=http_client_factory)
    address = (payload.get("address") or {}).get("evm") if isinstance(payload, dict) else None
    forbidden = {value.casefold() for value in (wallet, recipient, PUSD_TOKEN, NATIVE_USDC_TOKEN)}
    if not is_address(address) or address.casefold() in forbidden:
        raise RuntimeError("Bridge nu a returnat o adresă validă.")
    return address


async def transactions(bridge_address: str, *, http_client_factory: Any | None = None) -> list[dict]:
    payload = await _request("GET", f"/status/{bridge_address}", http_client_factory=http_client_factory)
    found = payload.get("transactions") if isinstance(payload, dict) else None
    if not isinstance(found, list):
        raise RuntimeError("Răspuns de status invalid de la Bridge.")
    return [item for item in found if isinstance(item, dict)]
