"""Risk engine: named red flags + a 0-100 trust score + a movement explainer.

Every deduction is named and explained in plain English — the report must
teach, not just score. This is due-diligence information, not financial advice.
"""

def _fmt_usd(x):
    if x is None:
        return "n/a"
    if abs(x) >= 1e9:
        return f"${x/1e9:.2f}B"
    if abs(x) >= 1e6:
        return f"${x/1e6:.2f}M"
    if abs(x) >= 1e3:
        return f"${x/1e3:.1f}K"
    return f"${x:.2f}" if abs(x) >= 0.01 else f"${x:.8f}"

def assess(market: dict, chain: dict) -> dict:
    score, flags, positives = 100, [], []

    def flag(sev, name, detail, deduct):
        nonlocal score
        score -= deduct
        flags.append({"severity": sev, "name": name, "detail": detail, "deduct": deduct})

    def good(name, detail):
        positives.append({"name": name, "detail": detail})

    # --- Insufficient-data guard: no market + no on-chain = no verdict ---
    if market.get("price_usd") is None and chain.get("exists") is not True:
        flag("critical", "Insufficient data to assess this token",
             "Neither CoinGecko market data nor Solana on-chain facts could be obtained (unresolved symbol, unlisted token, or network failure). Absence of red flags here means absence of data — do not treat this token as vetted.", 45)

    # --- On-chain authority checks (the classic Solana rug levers) ---
    if chain.get("exists") is None and chain.get("unreachable"):
        flag("medium", "On-chain data unavailable (RPC unreachable)",
             "Solana RPC endpoints did not answer, so mint/freeze authority and holder checks could not run. Re-run when connectivity returns — do not treat this token as verified.", 10)
    if not chain.get("mint") and market.get("price_usd") is not None:
        flag("medium", "On-chain verification missing (no Solana mint resolved)",
             "Market data exists, but no Solana mint could be resolved for this token, so mint/freeze authority and holder checks — the core rug signals — did not run. A Solana DD verdict without on-chain verification is provisional.", 12)
    if chain.get("exists") is False:
        flag("critical", "Mint account not found on Solana mainnet",
             "The address is not a live mint account. Wrong address, wrong network, or a scam copy.", 60)
    if chain.get("mint_authority_renounced") is False:
        flag("high", "Mint authority NOT renounced",
             f"Authority {chain.get('mint_authority')} can mint unlimited new supply and dilute holders.", 25)
    elif chain.get("mint_authority_renounced"):
        good("Mint authority renounced", "Supply cannot be inflated by the creator.")
    if chain.get("freeze_authority_present"):
        flag("high", "Freeze authority present",
             f"Authority {chain.get('freeze_authority')} can freeze holder token accounts (you may be unable to sell).", 20)
    elif chain.get("exists"):
        good("No freeze authority", "Holders cannot be frozen out of selling by an authority.")
    if chain.get("is_token_2022"):
        flag("medium", "Token-2022 mint",
             "Token-2022 supports extensions (transfer fees, hooks, permanent delegate). Verify which extensions are enabled before trusting it.", 5)

    # --- Holder concentration ---
    t10, t1 = chain.get("top10_share_pct"), chain.get("top1_share_pct")
    if t10 is not None:
        if t10 >= 80:
            flag("critical", f"Extreme holder concentration (top 10 hold {t10}%)",
                 "A handful of wallets can crash the price by selling. Note: exchange/pool accounts inflate this — check who the top holders are.", 25)
        elif t10 >= 50:
            flag("high", f"High holder concentration (top 10 hold {t10}%)",
                 "Top-10 wallets control a majority of supply; coordinated or single-wallet dumps are a real risk.", 15)
        elif t10 >= 30:
            flag("medium", f"Moderate holder concentration (top 10 hold {t10}%)",
                 "Concentration is elevated but not extreme; check whether top holders are pools/exchanges or insiders.", 7)
        else:
            good("Reasonably distributed holders", f"Top 10 token accounts hold {t10}% of supply.")
    if t1 is not None and t1 >= 25:
        flag("high", f"Single wallet holds {t1}%",
             "One account above 25% can move or kill the market alone (unless it is a known pool/exchange wallet).", 10)
    if chain.get("exists") and t10 is None:
        flag("medium", "Holder concentration unverified",
             "Neither Solana RPC largest-accounts nor CoinGecko Analyst top-holders returned a holder breakdown for this mint yet (common in a token's first minutes). Concentration — a core rug signal — is unknown, not clean.", 7)
    labeled = chain.get("cg_labeled_top10")
    if labeled:
        good("Top holders partly identified (CoinGecko Analyst)",
             f"{labeled} of the top-10 holders carry CoinGecko labels (known wallets/pools), "
             "so concentration can be attributed instead of guessed. Unlabeled top holders still warrant a manual check.")

    # --- Age ---
    # age_complete=False means capped pagination: age is only a lower
    # bound, so a small value must never be read as "brand-new".
    age = chain.get("age_days_approx")
    if age is not None:
        if age < 1 and chain.get("age_complete", True):
            flag("high", f"Brand-new token (~{age} days old)",
                 "Less than a day of history: no track record, highest rug/scam base rate.", 15)
        elif age < 7 and chain.get("age_complete", True):
            flag("medium", f"Very new token (~{age} days old)",
                 "Under a week old — treat all other signals as provisional.", 8)
        elif age > 180:
            good("Established on-chain history", f"Mint has existed for ~{age} days.")

    # --- Market structure (CoinGecko) ---
    mc, vol = market.get("market_cap_usd"), market.get("volume_24h_usd")
    liq = market.get("liquidity_usd")
    if mc is None and market.get("unavailable"):
        flag("medium", "Market data unavailable (CoinGecko unreachable)",
             "CoinGecko did not answer this run, so price/liquidity checks could not run. Re-run with connectivity — this is a data gap, not a token verdict.", 10)
    elif mc is None:
        flag("medium", "No CoinGecko market cap",
             "CoinGecko has no reliable market-cap figure — the token may be unlisted, illiquid, or too new to price.", 8)
    if liq is not None and not mc:
        # No market cap to ratio against (unlisted/new): judge the
        # absolute exit depth instead.
        if liq < 5000:
            flag("high", f"Extremely thin DEX liquidity ({_fmt_usd(liq)})",
                 "Under $5K of visible DEX liquidity: even a small sell can crater the price, and the pool can be pulled with minimal capital.", 15)
        elif liq < 25000:
            flag("medium", f"Thin DEX liquidity ({_fmt_usd(liq)})",
                 "Under $25K of visible DEX liquidity with no CoinGecko market cap — exit slippage risk is severe.", 7)
    if liq is not None and mc:
        ratio = liq / mc
        cex_major = (market.get("rank") or 10 ** 9) <= 200
        if ratio < 0.02 and cex_major:
            flag("medium", f"DEX-visible liquidity is thin vs market cap ({ratio*100:.1f}%)",
                 f"Only {_fmt_usd(liq)} sits in visible DEX pools against a {_fmt_usd(mc)} market cap, but this is a top-200 token whose depth mostly lives on centralized exchanges (not counted here). On-chain exits may still slip; CEX exits are the deeper route.", 7)
        elif ratio < 0.02:
            flag("high", f"Thin liquidity vs market cap ({ratio*100:.1f}%)",
                 f"Only {_fmt_usd(liq)} of visible liquidity backs a {_fmt_usd(mc)} market cap — small sells can crater the price.", 15)
        elif ratio < 0.08:
            flag("medium", f"Liquidity is thin ({ratio*100:.1f}% of market cap)",
                 "Exit slippage risk: selling a meaningful position may move the price against you.", 7)
        else:
            good("Healthy liquidity depth", f"Liquidity is {ratio*100:.1f}% of market cap.")
    if vol is not None and mc:
        vr = vol / mc
        if vr < 0.005 and market.get("dex_only_volume"):
            flag("low", "Low DEX trading activity",
                 f"DEX 24h volume is only {vr*100:.2f}% of market cap (CEX volume not included in this figure) — on-chain price discovery is weak.", 3)
        elif vr < 0.005:
            flag("medium", "Very low trading activity",
                 f"24h volume is only {vr*100:.2f}% of market cap — price discovery is weak and quotes may be stale.", 6)
        elif vr > 1.5:
            flag("medium", "Abnormally high turnover",
                 f"24h volume is {vr:.1f}x market cap — possible wash trading or a mania spike; verify on-chain volume.", 6)
    if market.get("rank") and market["rank"] <= 200:
        good("Top-200 market-cap rank", f"CoinGecko rank #{market['rank']} implies broad exchange coverage and scrutiny.")
    if market.get("trending"):
        good("Currently trending on CoinGecko", "High search attention right now — attention cuts both ways: liquidity up, exit-scam risk up too.")
    if market.get("resolution_unpinned"):
        flag("low", "Symbol-based lookup (unpinned resolution)",
             "The token was resolved from a symbol search, not a pasted mint address. Scam tokens copy famous symbols — verify the mint address matches the project's official one.", 3)
    dev = market.get("developer") or {}
    if dev.get("forks") is not None and (dev.get("forks") or 0) == 0 and (dev.get("stars") or 0) == 0:
        flag("low", "No visible developer activity",
             "CoinGecko shows no GitHub stars/forks — many memecoins have none, but it means no open-source accountability.", 3)

    score = max(0, min(100, score))
    if market.get("price_usd") is None and chain.get("exists") is not True:
        verdict = "INSUFFICIENT DATA — this token could not be verified; do not rely on the score"
        return {"trust_score": score, "verdict": verdict, "red_flags": flags, "positives": positives}
    if score >= 80:
        verdict = "LOW RISK (relative) — structure looks sound; still do your own research"
    elif score >= 60:
        verdict = "MODERATE RISK — usable with eyes open; named flags below matter"
    elif score >= 40:
        verdict = "HIGH RISK — multiple structural red flags; size accordingly or avoid"
    else:
        verdict = "EXTREME RISK — classic rug/scam structure; avoid unless you can verify the flags away"
    return {"trust_score": score, "verdict": verdict, "red_flags": flags, "positives": positives}

def explain_movement(market: dict) -> list:
    """'Why did it move?' — evidence-based bullets from CoinGecko deltas."""
    out = []
    ch = {k: market.get(k) for k in ("change_1h_pct", "change_24h_pct", "change_7d_pct", "change_30d_pct")}
    vol, mc = market.get("volume_24h_usd"), market.get("market_cap_usd")
    if ch["change_24h_pct"] is not None:
        d = ch["change_24h_pct"]
        direction = "up" if d >= 0 else "down"
        out.append(f"Price is {direction} {abs(d):.1f}% in 24h"
                   + (f" (1h: {ch['change_1h_pct']:+.1f}%, 7d: {ch['change_7d_pct']:+.1f}%)"
                      if ch["change_1h_pct"] is not None and ch["change_7d_pct"] is not None else "")
                   + ".")
        if vol and mc:
            vr = vol / mc
            if abs(d) >= 10 and vr >= 0.3:
                out.append(f"The move is volume-backed: 24h volume is {vr*100:.0f}% of market cap — real flow, not a thin-book artifact.")
            elif abs(d) >= 10 and vr < 0.05:
                out.append(f"Caution: a {abs(d):.0f}% move on only {vr*100:.1f}% turnover suggests a thin book — a few trades moved the price.")
    if ch["change_7d_pct"] is not None and ch["change_30d_pct"] is not None:
        if ch["change_7d_pct"] > 0 > ch["change_30d_pct"]:
            out.append("Short-term bounce inside a longer downtrend (7d up, 30d down) — relief rally pattern, not yet a trend reversal.")
        elif ch["change_7d_pct"] > 20 and ch["change_30d_pct"] > 20:
            out.append("Sustained uptrend on both 7d and 30d windows — momentum is established, late-entry risk rises.")
    dex_vol = market.get("dex_volume_24h_usd")
    if dex_vol and vol:
        share = min(100 * dex_vol / vol, 100)
        out.append(f"DEX pools account for ~{share:.0f}% of reported 24h volume (onchain pool volume vs CoinGecko total) — "
                   + ("flow is mostly on-chain/retail-driven." if share > 50 else "most flow is on centralized exchanges."))
    buys, sells = market.get("dex_buys_24h"), market.get("dex_sells_24h")
    if buys is not None and sells is not None and (buys + sells) > 0:
        ratio = buys / max(sells, 1)
        traders = market.get("dex_unique_traders_24h")
        out.append(f"On-chain flow (CoinGecko Analyst pools): {buys:,} buys vs {sells:,} sells in 24h "
                   f"(buy/sell ratio {ratio:.2f}" + (f", {traders:,} unique traders" if traders else "") + ") — "
                   + ("buyers are pressing; momentum is demand-led." if ratio >= 1.2 else
                      "sellers are pressing; distribution is outweighing demand." if ratio <= 0.83 else
                      "flow is roughly two-sided, no clear pressure."))
    if market.get("trending"):
        out.append("The token is on CoinGecko's trending list — retail attention/search interest is elevated, which often coincides with local tops.")
    if market.get("ath_change_pct") is not None:
        out.append(f"Price sits {abs(market['ath_change_pct']):.0f}% below its all-time high"
                   + (f" ({market.get('ath_date','')[:10]})" if market.get("ath_date") else "") + ".")
    if not out:
        out.append("Not enough CoinGecko history to explain recent movement (new or unlisted token).")
    return out
