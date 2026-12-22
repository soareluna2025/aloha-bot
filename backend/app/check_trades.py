"""Read-only check of the CLOB trade list; prints status codes, never credentials."""

from __future__ import annotations

import os
import time

import httpx

from .polymarket_private_auth import CLOB_BASE, PROFILE_WALLET_ADDRESS, _l2_headers, load_credentials

CASES = (
    ("ordine", "/data/orders", {}),
    ("tranzactii fara filtru", "/data/trades", {}),
    ("tranzactii pe piata", "/data/trades", {"market": "0x" + "0" * 63 + "1"}),
    ("tranzactii pe token", "/data/trades", {"asset_id": "1"}),
    ("tranzactii ca maker", "/data/trades", {"maker_address": PROFILE_WALLET_ADDRESS}),
    ("tranzactii ultima zi", "/data/trades", {"after": str(int(time.time()) - 86400)}),
)


def main() -> None:
    credentials = load_credentials()
    if credentials is None:
        raise SystemExit("Credentialele CLOB salvate nu pot fi citite.")
    print("executie:", os.getenv("ALOHABOT_REAL_ORDER_EXECUTION_ENABLED", "nesetat"))
    with httpx.Client(timeout=30) as client:
        for name, path, params in CASES:
            codes = []
            body = ""
            for _ in range(3):
                headers = _l2_headers(credentials, "GET", path, str(int(time.time())))
                response = client.get(CLOB_BASE + path, params=params, headers=headers)
                codes.append(response.status_code)
                if response.status_code != 200:
                    body = response.text[:120]
                time.sleep(1)
            print(f"{name}: {codes} {body}")


if __name__ == "__main__":
    main()
