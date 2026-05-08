#!/usr/bin/env python3
"""
Supreme Kelly U.S. Betting Engine
Uses the Kelly Criterion to size bets on Polymarket (Polygon) binary markets.

Required environment variables:
  POLY_PRIVATE_KEY  — Polygon wallet private key (hex, with or without 0x prefix)
  BANKROLL          — session bankroll in USDC (default: 50)

Optional:
  POLY_API_KEY      — Polymarket CLOB API key (for higher rate limits)
  MIN_VOLUME        — minimum market volume to consider (default: 5000)
  KELLY_FRACTION    — Kelly multiplier, e.g. 0.5 for half-Kelly (default: 0.5)
  MIN_BET           — minimum bet in USDC (default: 1.0)
  DRY_RUN           — set to "1" to log orders without submitting (default: 0)
"""

import os
import sys
import time
import json
import hmac
import hashlib
import requests
from decimal import Decimal, getcontext
from typing import Optional

from web3 import Web3
from web3.middleware import ExtraDataToPOAMiddleware
from eth_account import Account
from eth_account.signers.local import LocalAccount
from eth_account.messages import encode_defunct

# ---------------------------
# Config
# ---------------------------
getcontext().prec = 18

POLYGON_RPC    = "https://polygon-rpc.com"
CLOB_API       = "https://clob.polymarket.com"

PRIVATE_KEY    = os.getenv("POLY_PRIVATE_KEY", "")
BANKROLL       = float(os.getenv("BANKROLL", "50"))
API_KEY        = os.getenv("POLY_API_KEY", "")
MIN_VOLUME     = float(os.getenv("MIN_VOLUME", "5000"))
KELLY_FACTOR   = float(os.getenv("KELLY_FRACTION", "0.5"))
MIN_BET        = float(os.getenv("MIN_BET", "1.0"))
DRY_RUN        = os.getenv("DRY_RUN", "0") == "1"

if not PRIVATE_KEY:
    print("ERROR: Set POLY_PRIVATE_KEY environment variable.")
    sys.exit(1)

# ---------------------------
# Blockchain + account
# ---------------------------
w3 = Web3(Web3.HTTPProvider(POLYGON_RPC))
w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
if not w3.is_connected():
    print("ERROR: Cannot connect to Polygon RPC.")
    sys.exit(1)

account: LocalAccount = Account.from_key(PRIVATE_KEY)

# ---------------------------
# Polymarket L1 auth
# ---------------------------
def _l1_auth_headers(method: str, path: str, body: str = "") -> dict:
    """Build L1 (wallet-signed) auth headers for the Polymarket CLOB API."""
    ts = str(int(time.time()))
    nonce = "0"
    message = ts + method.upper() + path + body
    msg_hash = encode_defunct(text=message)
    signed = account.sign_message(msg_hash)
    sig = signed.signature.hex()
    headers = {
        "POLY_ADDRESS":   account.address,
        "POLY_SIGNATURE": sig,
        "POLY_TIMESTAMP": ts,
        "POLY_NONCE":     nonce,
        "Content-Type":   "application/json",
    }
    if API_KEY:
        headers["POLY_API_KEY"] = API_KEY
    return headers


def _get(path: str, params: Optional[dict] = None, auth: bool = False) -> dict | list:
    url = CLOB_API + path
    headers = _l1_auth_headers("GET", path) if auth else {}
    resp = requests.get(url, params=params, headers=headers, timeout=15)
    resp.raise_for_status()
    return resp.json()


def _post(path: str, payload: dict) -> dict:
    body = json.dumps(payload, separators=(",", ":"))
    headers = _l1_auth_headers("POST", path, body)
    resp = requests.post(CLOB_API + path, data=body, headers=headers, timeout=15)
    resp.raise_for_status()
    return resp.json()

# ---------------------------
# Market data
# ---------------------------
def fetch_us_markets(tag: str = "us-politics", limit: int = 30) -> list[dict]:
    """Return active binary markets from the Polymarket CLOB."""
    data = _get("/markets", params={"tag": tag, "limit": limit, "active": "true"})
    markets = data if isinstance(data, list) else data.get("data", [])
    result = []
    for m in markets:
        for token in m.get("tokens", []):
            if token.get("outcome") == "Yes":
                result.append({
                    "question":  m.get("question", ""),
                    "condition_id": m.get("condition_id", ""),
                    "token_id":  token.get("token_id", ""),
                    "outcome":   "Yes",
                    "price":     float(token.get("price", 0)),
                    "volume":    float(m.get("volume", 0)),
                })
    return result


def get_best_ask(token_id: str) -> float:
    """Return the current best ask price from the live order book."""
    book = _get("/book", params={"token_id": token_id})
    asks = book.get("asks", [])
    if not asks:
        return 0.0
    return float(min(asks, key=lambda a: float(a["price"]))["price"])


# ---------------------------
# Kelly Criterion
# ---------------------------
def kelly_fraction(prob_true: float, market_price: float) -> float:
    """Fractional Kelly bet size (positive = Yes, negative = No)."""
    if market_price <= 0 or market_price >= 1:
        return 0.0
    b = (1.0 - market_price) / market_price
    q = 1.0 - prob_true
    f = (prob_true * b - q) / b
    return f * KELLY_FACTOR


def estimate_true_prob(market_price: float) -> float:
    """
    Plug your model here: ML predictions, polling aggregates, sentiment, etc.
    The default naive placeholder assumes the market is slightly mis-priced
    by a constant edge toward the mean (0.5), adjusted by market price.
    Replace with a real signal before trading live.
    """
    # Naive mean-reversion signal: market underprices the "true" center
    edge = 0.05 * (1 - abs(2 * market_price - 1))  # shrinks near 0 and 1
    if market_price < 0.5:
        return market_price + edge
    return market_price - edge


# ---------------------------
# Order placement
# ---------------------------
def place_order(token_id: str, side: str, size_usdc: float, price: float) -> bool:
    """Submit a limit order to the Polymarket CLOB.

    side: "BUY" (bet Yes) or "SELL" (bet No)
    size_usdc: collateral in USDC (6 decimals on Polygon)
    price: limit price [0, 1]
    """
    if DRY_RUN:
        print(f"  [DRY RUN] {side} {size_usdc:.2f} USDC @ {price:.4f}  token={token_id[:12]}...")
        return True

    order = {
        "order": {
            "salt":          int(time.time() * 1000),
            "maker":         account.address,
            "signer":        account.address,
            "taker":         "0x0000000000000000000000000000000000000000",
            "tokenId":       token_id,
            "makerAmount":   str(int(size_usdc * 1e6)),
            "takerAmount":   str(int(size_usdc / price * 1e6)),
            "expiration":    str(int(time.time()) + 3600),
            "nonce":         "0",
            "feeRateBps":    "0",
            "side":          side,
            "signatureType": 0,
        },
        "owner":     account.address,
        "orderType": "GTC",
    }

    # Sign the order hash per Polymarket's EIP-712 scheme
    order_json = json.dumps(order["order"], separators=(",", ":"), sort_keys=True)
    msg = encode_defunct(text=order_json)
    sig = account.sign_message(msg).signature.hex()
    order["order"]["signature"] = sig

    resp = _post("/order", order)
    order_id = resp.get("orderID") or resp.get("id") or ""
    status = resp.get("status", "unknown")
    print(f"  Order {order_id[:12]}... status={status}")
    return status in ("matched", "live", "open")


# ---------------------------
# Interactive CLI
# ---------------------------
def _prompt_yes_no(question: str) -> bool:
    while True:
        ans = input(f"{question} [y/n]: ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False


def _show_banner():
    print("=" * 60)
    print("  Supreme Kelly Polymarket Betting Engine")
    print(f"  Wallet : {account.address}")
    print(f"  Bankroll: ${BANKROLL:.2f} USDC  |  Kelly factor: {KELLY_FACTOR}")
    print(f"  Dry run : {'YES (no orders will be sent)' if DRY_RUN else 'NO — real orders'}")
    print("=" * 60)


def run_interactive():
    _show_banner()

    tag = input("\nMarket tag to scan [us-politics]: ").strip() or "us-politics"
    limit_str = input("Max markets to fetch [30]: ").strip()
    limit = int(limit_str) if limit_str.isdigit() else 30

    print(f"\nFetching {limit} '{tag}' markets from Polymarket...\n")
    markets = fetch_us_markets(tag=tag, limit=limit)

    if not markets:
        print("No markets returned. Check the tag or API connectivity.")
        return

    candidates = []
    for m in markets:
        if m["volume"] < MIN_VOLUME:
            continue
        prob_true = estimate_true_prob(m["price"])
        f = kelly_fraction(prob_true, m["price"])
        size = abs(f) * BANKROLL
        if abs(f) < 0.001 or size < MIN_BET:
            continue
        m["prob_true"] = prob_true
        m["kelly_f"]   = f
        m["bet_size"]  = size
        candidates.append(m)

    if not candidates:
        print("No markets with a positive Kelly edge found.")
        return

    candidates.sort(key=lambda x: abs(x["kelly_f"]), reverse=True)

    print(f"{'#':<3}  {'Edge':>6}  {'Size':>8}  {'Side':<5}  Question")
    print("-" * 70)
    for i, m in enumerate(candidates, 1):
        side = "Yes" if m["kelly_f"] > 0 else "No"
        edge = abs(m["prob_true"] - m["price"])
        print(f"{i:<3}  {edge:>6.3f}  ${m['bet_size']:>7.2f}  {side:<5}  {m['question'][:45]}")

    print()
    sel = input("Enter market numbers to bet (e.g. 1,3) or 'all' or 'q' to quit: ").strip()
    if sel.lower() == "q":
        return

    if sel.lower() == "all":
        chosen = candidates
    else:
        indices = [int(x.strip()) - 1 for x in sel.split(",") if x.strip().isdigit()]
        chosen = [candidates[i] for i in indices if 0 <= i < len(candidates)]

    if not chosen:
        print("Nothing selected.")
        return

    print(f"\nAbout to place {len(chosen)} order(s).")
    if not _prompt_yes_no("Confirm?"):
        print("Aborted.")
        return

    bankroll = BANKROLL
    total_bet = 0.0

    for m in chosen:
        remaining = bankroll - total_bet
        size = min(m["bet_size"], remaining)
        if size < MIN_BET:
            print(f"SKIP {m['question'][:45]} — insufficient bankroll")
            continue

        side = "BUY" if m["kelly_f"] > 0 else "SELL"
        # Refresh live ask price before submitting
        try:
            live_price = get_best_ask(m["token_id"])
        except Exception:
            live_price = m["price"]
        if live_price <= 0:
            live_price = m["price"]

        print(f"\n>> {m['question'][:55]}")
        print(f"   est_prob={m['prob_true']:.3f}  live_ask={live_price:.4f}  size=${size:.2f}")

        ok = place_order(m["token_id"], side, size, live_price)
        if ok:
            total_bet += size

    print(f"\nDone. Capital deployed this session: ${total_bet:.2f} USDC")


# ---------------------------
# Entry point
# ---------------------------
if __name__ == "__main__":
    run_interactive()
