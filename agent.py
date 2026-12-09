"""Agent layer: goal-driven tool use with a visible reasoning trace.

The agent pursues one goal — "why did it move, and should I trust it?" —
by selecting tools based on what it has learned so far:

  resolve_identity ──► fetch_market (CoinGecko)
        │                    └─ price missing? ─► fetch_market_dex (GeckoTerminal)
        ├─► fetch_liquidity (GeckoTerminal pools)
        ├─► fetch_onchain (Solana RPC mint parse)
        │        └─ mint exists? ─► fetch_holders, fetch_age
        ├─► assess_risk (named-flag engine)
        └─► synthesize (narrative from tool facts only)

Every step is recorded in `agent_trace` (tool, decision, outcome) so a
judge — or another agent consuming the JSON — can audit exactly how the
verdict was reached. The narrative synthesizer is fact-bound: it may only
restate numbers returned by tools. An optional LLM backend
(LLM_API_KEY / LLM_BASE_URL / LLM_MODEL, OpenAI-compatible) can phrase the
narrative; it receives the same fact JSON and a no-advice instruction, and
any failure falls back to the deterministic composer. No tool can move
funds: all tools are read-only.
"""
import json, os, urllib.request

from coingecko import CoinGecko
from solana_rpc import SolanaRPC, is_probable_mint
from report import build_report

KNOWN = {
    "sol": ("solana", "So11111111111111111111111111111111111111112"),
    "bonk": ("bonk", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"),
    "jup": ("jupiter-exchange-solana", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"),
    "ray": ("raydium", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"),
    "wif": ("dogwifcoin", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"),
    "pyth": ("pyth-network", "HZ1JovNiVvGrGNiiYvEixVrjjG58xa6uRKdZyPj1XJdZ"),
}

class Agent:
    def __init__(self):
        self.cg = CoinGecko()
        self.rpc = SolanaRPC()
        self.trace = []
        self.sources = {"coingecko_plan": self.cg.plan,
                        "coingecko_key_origin": self.cg.key_origin}

    def _step(self, tool, decision, outcome):
        self.trace.append({"step": len(self.trace) + 1, "tool": tool,
                           "decision": decision, "outcome": outcome})

    # --- tools -------------------------------------------------------------
    def resolve_identity(self, query):
        q = query.strip()
        if is_probable_mint(q):
            self._step("resolve_identity", "input parses as a base58 mint address",
                       f"mint={q}")
            return {"mint": q, "coin_id": None, "pinned": True, "method": "mint"}
        if q.lower() in KNOWN:
            cid, mint = KNOWN[q.lower()]
            self._step("resolve_identity",
                       f"symbol '{q}' is in the pinned canonical map (spoof-safe)",
                       f"coingecko_id={cid}, mint={mint}")
            return {"mint": mint, "coin_id": cid, "pinned": True, "method": "pinned-symbol"}
        data, meta = self.cg.search(q)
        self.sources["coingecko_search"] = meta
        coins = (data or {}).get("coins") or []
        exact = [c for c in coins if (c.get("symbol") or "").lower() == q.lower()]
        ranked = sorted(exact or coins, key=lambda c: c.get("market_cap_rank") or 10 ** 9)
        if ranked:
            cid = ranked[0].get("id")
            self._step("resolve_identity",
                       f"symbol '{q}' not pinned; CoinGecko search found {len(coins)} candidates, "
                       f"picked best-ranked '{cid}' — resolution is UNPINNED, verify the mint",
                       f"coingecko_id={cid}, candidates={len(coins)}")
            return {"mint": None, "coin_id": cid, "pinned": False, "method": "search"}
        mint, gmeta = self.cg.dex_search_mint(q)
        self.sources["geckoterminal_search"] = gmeta
        if mint:
            self._step("resolve_identity",
                       f"CoinGecko search unavailable; GeckoTerminal pool search resolved '{q}' "
                       "to a Solana mint — resolution is UNPINNED, verify the mint",
                       f"mint={mint}, pool={gmeta.get('pool')}")
            return {"mint": mint, "coin_id": None, "pinned": False, "method": "dex-search"}
        self._step("resolve_identity", f"no CoinGecko or GeckoTerminal match for '{q}'", "unresolved")
        return {"mint": None, "coin_id": None, "pinned": False, "method": "unresolved"}

    def fetch_market(self, ident):
        from dd_agent import market_from_cg
        trending_ids = set()
        tdata, tmeta = self.cg.trending()
        self.sources["coingecko_trending"] = tmeta
        for c in (tdata or {}).get("coins", []):
            trending_ids.add((c.get("item") or {}).get("id"))
        cg_data, cg_meta = None, {}
        mint, coin_id = ident["mint"], ident["coin_id"]
        if mint and not coin_id:
            cg_data, cg_meta = self.cg.by_contract(mint)
            if cg_data:
                coin_id = cg_data.get("id")
        if coin_id:
            cg_data, cg_meta = self.cg.by_id(coin_id)
            if cg_data and not mint:
                mint = (cg_data.get("platforms") or {}).get("solana")
                if mint:
                    self._step("fetch_market", "CoinGecko coin record carries a Solana platform mint",
                               f"mint={mint}")
                else:
                    plats = [p for p in (cg_data.get("platforms") or {}) if p]
                    self._step("fetch_market",
                               "CoinGecko coin record has no Solana platform mint"
                               + (f" (platforms: {', '.join(plats[:4])})" if plats else ""),
                               "on-chain tools will be skipped; verdict marked provisional")
        self.sources["coingecko_coin"] = cg_meta
        market = market_from_cg(cg_data, trending_ids)
        # Analyst onchain token info: fills DEX-side gaps and can resolve
        # the CoinGecko coin id for a bare mint.
        if mint and self.cg.plan == "analyst":
            oc, ocmeta = self.cg.onchain_token(mint)
            self.sources["coingecko_onchain_token"] = ocmeta
            if oc:
                if not market.get("id") and oc.get("coingecko_coin_id"):
                    market["id"] = oc["coingecko_coin_id"]
                for k in ("name", "symbol", "price_usd", "fdv_usd", "market_cap_usd"):
                    if market.get(k) is None and oc.get(k) is not None:
                        market[k] = oc[k]
                if oc.get("dex_volume_24h_usd") is not None:
                    market["dex_volume_24h_usd"] = oc["dex_volume_24h_usd"]
                if oc.get("total_reserve_usd") is not None:
                    market["onchain_total_reserve_usd"] = oc["total_reserve_usd"]
                self._step("fetch_onchain_token",
                           "CoinGecko Analyst /onchain/networks/solana/tokens/{mint} answered",
                           f"dex_price=${oc.get('price_usd')}, reserve=${oc.get('total_reserve_usd')}, "
                           f"dex_vol24h=${oc.get('dex_volume_24h_usd')}")
        if market.get("price_usd") is not None:
            self._step("fetch_market", "CoinGecko /coins/{id} returned market data",
                       f"price=${market['price_usd']}, mcap=${market.get('market_cap_usd')}")
        else:
            self._step("fetch_market",
                       "CoinGecko main API returned no price (unreachable or unlisted); "
                       "falling back to GeckoTerminal onchain market data (CoinGecko product)",
                       f"source={cg_meta.get('source')}, error={cg_meta.get('error')}")
            if mint:
                gt, gmeta = self.cg.dex_token_market(mint)
                self.sources["geckoterminal_token"] = gmeta
                for k, v in gt.items():
                    if market.get(k) is None and v is not None:
                        market[k] = v
                        if k == "volume_24h_usd":
                            market["dex_only_volume"] = True
                if gt.get("price_usd") is not None:
                    market["unavailable"] = False
                    self._step("fetch_market_dex", "GeckoTerminal token endpoint answered",
                               f"price=${gt['price_usd']}, fdv=${gt.get('fdv_usd')}")
        if not market.get("id") and market.get("price_usd") is None:
            market["unavailable"] = cg_meta.get("source") == "error"
        return market, mint

    def fetch_liquidity(self, mint, market):
        # Analyst onchain pools first (reserves + 24h buy/sell flow);
        # GeckoTerminal is the keyless fallback.
        if self.cg.plan == "analyst":
            oc, ocmeta = self.cg.onchain_pools(mint)
            self.sources["coingecko_onchain_pools"] = ocmeta
            if oc.get("liquidity_usd") is not None:
                market["liquidity_usd"] = oc["liquidity_usd"]
                market["dex_pools"] = oc["pools"]
                market["dex_pool_count"] = oc["pool_count"]
                market["dex_buys_24h"] = oc["buys_24h"]
                market["dex_sells_24h"] = oc["sells_24h"]
                market["dex_unique_traders_24h"] = oc["unique_traders_24h"]
                market["oldest_pool_created_at"] = oc["oldest_pool_created_at"]
                dex_vol = sum(float(p["volume_24h_usd"]) for p in oc["pools"]
                              if p.get("volume_24h_usd"))
                if dex_vol and market.get("dex_volume_24h_usd") is None:
                    market["dex_volume_24h_usd"] = round(dex_vol, 2)
                self._step("fetch_liquidity",
                           "CoinGecko Analyst /onchain/.../pools: summed pool reserves + 24h flow",
                           f"liquidity=${oc['liquidity_usd']}, pools={oc['pool_count']}, "
                           f"buys={oc['buys_24h']}, sells={oc['sells_24h']}")
                return market
            self._step("fetch_liquidity",
                       "Analyst onchain pools returned nothing; falling back to GeckoTerminal",
                       f"source={ocmeta.get('source')}, error={ocmeta.get('error')}")
        liq, meta = self.cg.dex_liquidity_usd(mint)
        market["liquidity_usd"] = liq
        pools = meta.get("pools") or []
        dex_vol = sum(float(p["volume_24h_usd"]) for p in pools if p.get("volume_24h_usd"))
        if dex_vol:
            market["dex_volume_24h_usd"] = round(dex_vol, 2)
        self.sources["geckoterminal_liquidity"] = meta
        self._step("fetch_liquidity", "summed GeckoTerminal pool reserves for the mint",
                   f"liquidity=${liq}, top_pools={len(pools)}")
        return market

    def fetch_onchain(self, mint, market=None):
        chain = self.rpc.mint_facts(mint)
        if chain.get("unreachable"):
            self._step("fetch_onchain", "all Solana RPC endpoints timed out",
                       "on-chain section marked as data gap; dependent tools skipped")
            self.sources["solana_rpc"] = "unreachable"
            return chain
        if chain.get("exists") is False:
            self._step("fetch_onchain", "RPC answered: no mint account at this address",
                       "exists=false")
            self.sources["solana_rpc"] = self.rpc.used
            return chain
        self._step("fetch_onchain", "parsed SPL mint account",
                   f"mint_auth_renounced={chain.get('mint_authority_renounced')}, "
                   f"freeze={chain.get('freeze_authority_present')}, supply={chain.get('supply_ui')}")
        holders = self.rpc.holder_concentration(mint, chain.get("supply_ui"))
        chain.update({k: v for k, v in holders.items() if k != "rpc"})
        self._step("fetch_holders", "getTokenLargestAccounts vs total supply",
                   f"top10={chain.get('top10_share_pct')}%, top1={chain.get('top1_share_pct')}%")
        # Analyst top holders: labeled holder list cross-checks the RPC
        # concentration read and identifies known wallets when labeled.
        if self.cg.plan == "analyst":
            th, thmeta = self.cg.onchain_top_holders(mint)
            self.sources["coingecko_onchain_top_holders"] = thmeta
            if th:
                chain["cg_top_holders"] = th["holders"]
                chain["cg_top10_share_pct"] = th["top10_share_pct"]
                chain["cg_top1_share_pct"] = th["top1_share_pct"]
                chain["cg_labeled_top10"] = th["labeled_top10"]
                chain["cg_holders_updated_at"] = th["last_updated_at"]
                if chain.get("top10_share_pct") is None and th["top10_share_pct"] is not None:
                    chain["top10_share_pct"] = th["top10_share_pct"]
                    chain["top1_share_pct"] = th["top1_share_pct"]
                    chain["holders_source"] = "coingecko-analyst"
                self._step("fetch_top_holders",
                           "CoinGecko Analyst /onchain/.../top_holders answered",
                           f"cg_top10={th['top10_share_pct']}%, cg_top1={th['top1_share_pct']}%, "
                           f"labeled={th['labeled_top10']}/10")
        chain.update(self.rpc.token_age(mint))
        # ATH-date floor: the token provably traded on its ATH date, so
        # age >= days since then. Rescues busy tokens whose capped RPC
        # pagination only reaches back minutes.
        ath = (market or {}).get("ath_date")
        if ath:
            try:
                import datetime
                ath_ts = datetime.datetime.fromisoformat(ath.replace("Z", "+00:00")).timestamp()
                import time as _time
                floor_days = round((_time.time() - ath_ts) / 86400, 1)
                if floor_days > (chain.get("age_days_approx") or 0):
                    chain["age_days_approx"] = floor_days
                    chain["age_floor_source"] = "coingecko_ath_date"
            except Exception:
                pass
        self._step("fetch_age", "oldest mint signature (capped pagination) + ATH-date floor",
                   f"age_days≈{chain.get('age_days_approx')}, complete={chain.get('age_complete')}")
        self.sources["solana_rpc"] = self.rpc.used
        return chain

    # --- synthesis ---------------------------------------------------------
    def synthesize(self, report):
        facts = {"token": report["token"], "market": report["market"],
                 "onchain": {k: v for k, v in report["onchain"].items() if k != "top_accounts"},
                 "risk": report["risk"], "movement": report["movement_explanation"]}
        llm = self._llm_narrative(facts)
        if llm:
            self._step("synthesize", "LLM backend phrased the narrative from tool facts only",
                       "llm")
            return llm
        self._step("synthesize", "deterministic fact-bound composer (no LLM configured)",
                   "composer")
        return self._compose(facts)

    def _compose(self, f):
        m, c, r = f["market"], f["onchain"], f["risk"]
        name = f["token"].get("name") or "This token"
        parts = [f"{name} scores {r['trust_score']}/100 — {r['verdict'].split('—')[0].strip().lower()}."]
        if m.get("change_24h_pct") is not None:
            parts.append(f"It moved {m['change_24h_pct']:+.1f}% in 24h; "
                         + (f["movement"][1] if len(f["movement"]) > 1 else f["movement"][0]).rstrip(".") + ".")
        if r["red_flags"]:
            top = r["red_flags"][0]
            parts.append(f"The biggest concern is: {top['name'].lower()}.")
        else:
            parts.append("No structural red flags triggered on the checks that ran.")
        if c.get("unreachable"):
            parts.append("On-chain checks could not run this time, so treat the score as provisional.")
        parts.append("This is due-diligence information, not a buy or sell recommendation.")
        return " ".join(parts)

    def _llm_narrative(self, facts):
        key, base, model = (os.environ.get("LLM_API_KEY"), os.environ.get("LLM_BASE_URL"),
                            os.environ.get("LLM_MODEL"))
        if not (key and base and model):
            return None
        prompt = ("Write a 3-4 sentence due-diligence summary using ONLY the JSON facts below. "
                  "Cite the trust score and the top red flag if any. Never give buy/sell advice. "
                  "If data is marked unavailable, say the check could not run.\n\n"
                  + json.dumps(facts, default=str)[:6000])
        try:
            body = json.dumps({"model": model, "max_tokens": 300,
                               "messages": [{"role": "user", "content": prompt}]}).encode()
            req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body,
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": f"Bearer {key}"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read().decode())
            text = out["choices"][0]["message"]["content"].strip()
            return text or None
        except Exception:
            return None

    # --- main loop ---------------------------------------------------------
    def run(self, query):
        ident = self.resolve_identity(query)
        market, mint = self.fetch_market(ident)
        if mint:
            market = self.fetch_liquidity(mint, market)
            chain = self.fetch_onchain(mint, market)
        else:
            chain = {"mint": None}
            self._step("fetch_onchain", "no Solana mint resolved; on-chain tools skipped",
                       "market-only report")
            self.sources["solana_rpc"] = "skipped: no Solana mint resolved"
        if not ident["pinned"] and ident["method"] in ("search", "dex-search"):
            market["resolution_unpinned"] = True
        if not market.get("name"):
            market.setdefault("symbol", query.strip())
        report = build_report(query, market, chain, self.sources)
        report["resolution"] = ident
        report["agent_trace"] = self.trace
        report["narrative"] = self.synthesize(report)
        report["agent_trace"] = self.trace
        return report
