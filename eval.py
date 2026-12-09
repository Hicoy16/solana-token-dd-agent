#!/usr/bin/env python3
"""Score calibration / sanity eval.

Checks the trust score behaves like a measurement, not vibes:
1. Separation: known-good structures score high, rug-pattern structures low.
2. Monotonicity: switching on any single rug lever never raises the score.
3. Weights are explicit (see WEIGHTS below and README).

Run: python3 eval.py   (offline, deterministic)
"""
import copy, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from risk import assess

WEIGHTS = {
    "Mint account not found": -60, "Mint authority NOT renounced": -25,
    "Freeze authority present": -20, "Extreme holder concentration (top10>=80%)": -25,
    "High holder concentration (top10>=50%)": -15, "Moderate concentration (top10>=30%)": -7,
    "Single wallet >=25%": -10, "Brand-new (<1d)": -15, "Very new (<7d)": -8,
    "Thin liquidity (<2% mcap)": -15, "Thin liquidity (<8% mcap)": -7,
    "No CoinGecko market cap": -8, "Data unavailable (per source)": -10,
    "Very low / abnormal turnover": -6, "Token-2022": -5,
    "No developer activity": -3, "Unpinned symbol resolution": -3,
}

def load(name):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", f"{name}.json")) as f:
        return json.load(f)

def score(blob):
    return assess(blob["market"], blob["chain"])["trust_score"]

def main():
    bonk, jup, sketchy = load("bonk"), load("jup"), load("sketchy")
    cases = [("BONK (established, renounced, deep liq)", bonk, "good"),
             ("JUP (established DEX token)", jup, "good"),
             ("Sketchy sample (all rug levers on)", sketchy, "bad")]
    print("== Separation ==")
    for name, blob, label in cases:
        print(f"  {score(blob):3d}/100  [{label}] {name}")
    good_min = min(score(b) for _, b, l in cases if l == "good")
    bad_max = max(score(b) for _, b, l in cases if l == "bad")
    print(f"  separation margin: good_min({good_min}) - bad_max({bad_max}) = {good_min - bad_max}")
    assert good_min - bad_max >= 50, "separation too weak"

    print("\n== Monotonicity (each lever on BONK must not raise the score) ==")
    base = score(bonk)
    levers = {
        "mint authority on": lambda b: b["chain"].update(mint_authority_renounced=False, mint_authority="X"),
        "freeze authority on": lambda b: b["chain"].update(freeze_authority_present=True, freeze_authority="X"),
        "top10 -> 85%": lambda b: b["chain"].update(top10_share_pct=85.0, top1_share_pct=40.0),
        "age -> 0.2d": lambda b: b["chain"].update(age_days_approx=0.2),
        "liquidity -> $1k": lambda b: b["market"].update(liquidity_usd=1000),
        "token-2022": lambda b: b["chain"].update(is_token_2022=True),
    }
    for name, fn in levers.items():
        b = copy.deepcopy(bonk); fn(b); s = score(b)
        print(f"  {name:22s} {base} -> {s}  (delta {s - base:+d})")
        assert s < base, f"lever '{name}' did not lower the score"
    print("\nAll calibration checks passed.")
    print("\nWeights (max deduction per flag):")
    for k, v in WEIGHTS.items():
        print(f"  {v:+4d}  {k}")

if __name__ == "__main__":
    main()
