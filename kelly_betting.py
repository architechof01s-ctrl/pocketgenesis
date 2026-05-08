#!/usr/bin/env python3
"""
Supreme Kelly U.S. Betting Engine
Uses the Kelly Criterion to size bets on Polymarket (Polygon) binary markets.
Reads POLY_PRIVATE_KEY and BANKROLL from environment.
"""

import os
import sys
import requests
from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from eth_account import Account
from eth_account.signers.local import LocalAccount
from decimal import Decimal, getcontext

# ---------------------------
# Config
# ---------------------------
getcontext().prec = 18

POLYGON_RPC = "https://polygon-rpc.com"
USDC_CONTRACT = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"  # Polygon USDC
POLYMARKET_CLOB_API = "https://clob.polymarket.com"

PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY")
BANKROLL = float(os.getenv("BANKROLL", "50"))

if not PRIVATE_KEY:
    print("Set POLY_PRIVATE_KEY environment variable.")
    sys.exit(1)

# ---------------------------
# Blockchain connection
# ---------------------------
w3 = Web3(Web3.HTTPProvider(POLYGON_RPC))
w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
assert w3.is_connected(), "Failed to connect to Polygon"

account: LocalAccount = Account.from_key(PRIVATE_KEY)
print(f"Wallet: {account.address} | Bankroll: ${BANKROLL:.2f}")

# ---------------------------
# Market data
# ---------------------------
def fetch_us_markets() -> list[dict]:
    """Fetch binary markets related to US events from Polymarket's CLOB.

    Returns list of dicts with keys: question, token_id, outcome, price, volume.
    Replace the stub below with a live API call when ready.
    """
    # resp = requests.get(f"{POLYMARKET_CLOB_API}/markets", params={"tag": "us-politics", "limit": 20})
    # resp.raise_for_status()
    # return resp.json()
    return [
        {
            "question": "Will Biden win 2024 popular vote?",
            "token_id": "0x123...",
            "outcome": "Yes",
            "price": 0.45,
            "volume": 500000,
        },
        {
            "question": "Will Trump be convicted before election?",
            "token_id": "0x456...",
            "outcome": "Yes",
            "price": 0.60,
            "volume": 200000,
        },
        {
            "question": "Will US GDP growth > 2% in Q3?",
            "token_id": "0x789...",
            "outcome": "Yes",
            "price": 0.55,
            "volume": 100000,
        },
    ]


def get_market_probability(market_price: float) -> float:
    """Return estimated true probability of the Yes outcome.

    Plug in your own model here: polls, sentiment, ML, etc.
    The naive placeholder below assumes a fixed 0.55 edge regardless of price.
    """
    return 0.55


# ---------------------------
# Kelly Criterion
# ---------------------------
def kelly_fraction(prob_true: float, market_price: float, k_factor: float = 0.5) -> float:
    """Fractional Kelly bet size relative to bankroll.

    Positive means bet Yes, negative means bet No.
    k_factor < 1 reduces variance (0.5 = half-Kelly).
    """
    if market_price <= 0 or market_price >= 1:
        return 0.0
    b = (1.0 - market_price) / market_price  # decimal odds on Yes
    q = 1.0 - prob_true
    f = (prob_true * b - q) / b
    return f * k_factor


def bet_size(fraction: float, bankroll: float) -> float:
    return abs(fraction) * bankroll


# ---------------------------
# Bet execution
# ---------------------------
def place_bet(token_id: str, side: str, amount_usdc: float, price: float) -> bool:
    """Submit a bet via the Polymarket CLOB API or CTF exchange contract.

    The actual transaction logic is left as a stub so the engine can be tested
    without risk. Fill in the order construction and signing when ready to go live.
    """
    print(f"  Betting ${amount_usdc:.2f} on {side} @ {price:.2f}")
    # nonce = w3.eth.get_transaction_count(account.address)
    # txn = ...  # build CLOB order or CTF exchange call
    # signed = account.sign_transaction(txn)
    # tx_hash = w3.eth.send_raw_transaction(signed.rawTransaction)
    # receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    # return receipt.status == 1
    return True


# ---------------------------
# Main
# ---------------------------
def main():
    markets = fetch_us_markets()
    print(f"\nFound {len(markets)} US markets.\n")
    bankroll = BANKROLL
    total_bet = 0.0

    for m in markets:
        question = m["question"]
        market_price = m["price"]
        volume = m["volume"]
        token_id = m["token_id"]

        if volume < 5000:
            print(f"SKIP {question} — low volume (${volume})")
            continue

        prob_true = get_market_probability(market_price)
        f = kelly_fraction(prob_true, market_price, k_factor=0.5)

        if -0.001 < f < 0.001:
            print(f"NO EDGE {question} (f={f:.4f})")
            continue

        side = "Yes" if f > 0 else "No"
        size = bet_size(f, bankroll)

        if size < 1.0:
            print(f"SKIP {question} — bet too small (${size:.2f})")
            continue

        remaining = bankroll - total_bet
        if size > remaining:
            size = remaining
        if size < 1.0:
            break

        print(f"BET  {question}")
        print(f"     market={market_price:.2f}  est={prob_true:.2f}  edge={abs(prob_true - market_price):.2f}")
        print(f"     f={f:.4f}  size=${size:.2f}")

        if place_bet(token_id, side, size, market_price):
            total_bet += size
            bankroll -= size
        print()

    print(f"Session complete. Capital deployed: ${total_bet:.2f}")


if __name__ == "__main__":
    main()
