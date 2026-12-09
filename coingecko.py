"""CoinGecko client: Analyst key when available, public tier otherwise.

Design notes
------------
- Key resolution order: COINGECKO_API_KEY env var, then the credentials
  file at ~/.coingecko/credentials (mode 600; override the path with
  COINGECKO_API_KEY_FILE). The key is read at runtime only — it is never
  logged, printed, or written to the repo.
- When a key is present the client uses the Analyst/Pro host
  (pro-api.coingecko.com) with the `x-cg-pro-api-key` header, which also
  unlocks the CoinGecko onchain endpoints (token info, pools, top
  holders). Set COINGECKO_PRO=0 to force the Demo header + public host.
  With no key at all, the free public tier still serves the core
  endpoints, and GeckoTerminal covers DEX liquidity.
- File cache (TTL 90s) + exponential backoff on 429/5xx/timeouts so a
  rate-limit or a flaky network never kills a demo.
- Every call returns (data, meta) where meta records source: live|cache|error.
"""
import json, os, time, urllib.request, urllib.error, hashlib

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
TTL = 90

def _cache_path(url):
    return os.path.join(CACHE_DIR, hashlib.sha256(url.encode()).hexdigest() + ".json")

def _cache_get(url):
    p = _cache_path(url)
    try:
        with open(p) as f:
            blob = json.load(f)
        if time.time() - blob["ts"] < TTL:
            return blob["data"]
    except Exception:
        pass
    return None

def _cache_put(url, data):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(_cache_path(url), "w") as f:
            json.dump({"ts": time.time(), "data": data}, f)
    except Exception:
        pass

def _load_api_key():
    """COINGECKO_API_KEY env first, then ~/.coingecko/credentials.

    Returns (key, origin) where origin is 'env' | 'credentials-file' | None.
    The key value itself is never logged anywhere."""
    env_key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if env_key:
        return env_key, "env"
    path = os.environ.get("COINGECKO_API_KEY_FILE", "").strip() or os.path.expanduser(
        "~/.coingecko/credentials")
    try:
        with open(path) as f:
            file_key = f.read().strip()
        if file_key:
            return file_key, "credentials-file"
    except Exception:
        pass
    return "", None

class CoinGecko:
    def __init__(self, api_key=None, pro=None, timeout=8, retries=2):
        if api_key is not None:
            self.key, self.key_origin = api_key, "explicit"
        else:
            self.key, self.key_origin = _load_api_key()
        if pro is not None:
            self.pro = pro
        elif os.environ.get("COINGECKO_PRO", "").strip() in ("0", "1"):
            self.pro = os.environ["COINGECKO_PRO"].strip() == "1"
        else:
            # A key with no explicit COINGECKO_PRO means Analyst/Pro.
            self.pro = bool(self.key)
        self.plan = "analyst" if (self.key and self.pro) else ("demo" if self.key else "public")
        self.base = "https://pro-api.coingecko.com/api/v3" if (self.key and self.pro) else "https://api.coingecko.com/api/v3"
        self.timeout, self.retries = timeout, retries
        self.fails = 0  # circuit breaker after 2 consecutive transport failures

    def _headers(self):
        h = {"User-Agent": "solana-dd-agent/1.0 (+hackathon)", "Accept": "application/json"}
        if self.key:
            h["x-cg-pro-api-key" if self.pro else "x-cg-demo-api-key"] = self.key
        return h

    def get(self, path):
        """GET path -> (data|None, meta). Never raises."""
        url = self.base + path
        cached = _cache_get(url)
        if cached is not None:
            return cached, {"source": "cache", "url": url}
        if self.fails >= 2:
            return None, {"source": "error", "error": "CoinGecko unreachable this run (circuit breaker)", "url": url}
        last = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(url, headers=self._headers())
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.loads(r.read().decode())
                _cache_put(url, data)
                return data, {"source": "live", "url": url}
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
                if e.code == 404:
                    return None, {"source": "error", "error": "not found (404)", "url": url}
                if e.code in (429, 500, 502, 503) and attempt < self.retries - 1:
                    time.sleep(min(2 ** attempt * 1.5, 8))
                    continue
                break
            except Exception as e:  # timeouts, DNS, egress hiccups
                last = f"{type(e).__name__}: {e}"
                self.fails += 1
                if attempt < self.retries - 1 and self.fails < 2:
                    time.sleep(1.0)
                    continue
                break
        stale = None
        try:
            with open(_cache_path(url)) as f:
                stale = json.load(f)["data"]
        except Exception:
            pass
        if stale is not None:
            return stale, {"source": "stale-cache", "error": last, "url": url}
        return None, {"source": "error", "error": last, "url": url}

    def by_contract(self, mint):
        return self.get(f"/coins/solana/contract/{mint}")

    def by_id(self, coin_id):
        return self.get(f"/coins/{coin_id}?localization=false&tickers=true&market_data=true"
                        "&community_data=true&developer_data=true&sparkline=false")

    def trending(self):
        return self.get("/search/trending")

    def search(self, q):
        return self.get(f"/search?query={urllib.parse.quote(q)}")

    # --- Analyst onchain endpoints (pro host + x-cg-pro-api-key only) ---
    def _onchain_unavailable(self, path):
        return None, {"source": "skipped", "plan": self.plan,
                      "error": "CoinGecko onchain endpoints need an Analyst/Pro key",
                      "url": self.base + path}

    def onchain_token(self, mint):
        """GET /onchain/networks/solana/tokens/{mint} (Analyst).

        Returns (parsed_dict|{}, meta): DEX price, FDV/mcap, 24h DEX
        volume, total pool reserve, linked CoinGecko coin id."""
        path = f"/onchain/networks/solana/tokens/{mint}"
        if self.plan != "analyst":
            return {}, self._onchain_unavailable(path)[1]
        data, meta = self.get(path)
        if not data:
            return {}, meta
        at = ((data.get("data") or {}).get("attributes") or {})
        def f(key):
            try:
                return float(at[key]) if at.get(key) is not None else None
            except (TypeError, ValueError):
                return None
        vol = at.get("volume_usd") or {}
        return {
            "name": at.get("name"), "symbol": at.get("symbol"),
            "coingecko_coin_id": at.get("coingecko_coin_id"),
            "decimals": at.get("decimals"),
            "price_usd": f("price_usd"), "fdv_usd": f("fdv_usd"),
            "market_cap_usd": f("market_cap_usd"),
            "total_reserve_usd": f("total_reserve_in_usd"),
            "dex_volume_24h_usd": float(vol["h24"]) if vol.get("h24") else None,
        }, meta

    def onchain_pools(self, mint):
        """GET /onchain/networks/solana/tokens/{mint}/pools (Analyst).

        Returns (parsed_dict|{}, meta): summed pool reserves (DEX
        liquidity), top pools with reserve/volume/24h buy-sell counts,
        and the oldest pool creation time (a DEX-age signal)."""
        path = f"/onchain/networks/solana/tokens/{mint}/pools"
        if self.plan != "analyst":
            return {}, self._onchain_unavailable(path)[1]
        data, meta = self.get(path)
        if not data:
            return {}, meta
        total, pools, buys, sells, traders, oldest = 0.0, [], 0, 0, 0, None
        for p in data.get("data") or []:
            at = p.get("attributes") or {}
            def f(key, _at=at):
                try:
                    return float(_at[key]) if _at.get(key) is not None else None
                except (TypeError, ValueError):
                    return None
            res = f("reserve_in_usd") or 0.0
            total += res
            tx = (at.get("transactions") or {}).get("h24") or {}
            buys += int(tx.get("buys") or 0)
            sells += int(tx.get("sells") or 0)
            traders += int(tx.get("unique_traders") or 0)
            created = at.get("pool_created_at")
            if created and (oldest is None or created < oldest):
                oldest = created
            pools.append({"name": at.get("name"), "address": at.get("address"),
                          "reserve_usd": res,
                          "volume_24h_usd": (at.get("volume_usd") or {}).get("h24"),
                          "buys_24h": tx.get("buys"), "sells_24h": tx.get("sells"),
                          "pool_created_at": created})
        if not pools:
            return {}, meta
        pools.sort(key=lambda x: x["reserve_usd"] or 0, reverse=True)
        return {"liquidity_usd": round(total, 2), "pools": pools[:5],
                "pool_count": len(pools), "buys_24h": buys, "sells_24h": sells,
                "unique_traders_24h": traders, "oldest_pool_created_at": oldest}, meta

    def onchain_top_holders(self, mint):
        """GET /onchain/networks/solana/tokens/{mint}/top_holders (Analyst).

        Returns (parsed_dict|{}, meta): ranked holders with percentage of
        supply + USD value + labels when CoinGecko knows them, and the
        top-10 / top-1 shares computed from those percentages."""
        path = f"/onchain/networks/solana/tokens/{mint}/top_holders"
        if self.plan != "analyst":
            return {}, self._onchain_unavailable(path)[1]
        data, meta = self.get(path)
        if not data:
            return {}, meta
        at = ((data.get("data") or {}).get("attributes") or {})
        holders = []
        for h in at.get("holders") or []:
            try:
                pct = float(h["percentage"]) if h.get("percentage") is not None else None
            except (TypeError, ValueError):
                pct = None
            try:
                val = float(h["value"]) if h.get("value") is not None else None
            except (TypeError, ValueError):
                val = None
            holders.append({"rank": h.get("rank"), "address": h.get("address"),
                            "label": h.get("label"), "percentage": pct, "value_usd": val})
        if not holders:
            return {}, meta
        pcts = [h["percentage"] for h in holders if h["percentage"] is not None]
        return {"holders": holders[:10],
                "top10_share_pct": round(sum(pcts[:10]), 2) if pcts else None,
                "top1_share_pct": round(pcts[0], 2) if pcts else None,
                "labeled_top10": sum(1 for h in holders[:10] if h.get("label")),
                "last_updated_at": at.get("last_updated_at")}, meta

    def dex_search_mint(self, query):
        """Resolve a symbol/name to a Solana mint via GeckoTerminal pool
        search (fallback when CoinGecko /search is unreachable).
        Returns (mint|None, meta)."""
        url = ("https://api.geckoterminal.com/api/v2/search/pools?query="
               + urllib.parse.quote(query) + "&network=solana&page=1")
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "solana-dd-agent/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode())
        except Exception as e:
            return None, {"source": "error", "error": f"{type(e).__name__}: {e}", "url": url}
        for p in data.get("data") or []:
            rel = (p.get("relationships") or {}).get("base_token", {}).get("data") or {}
            tid = rel.get("id") or ""
            if tid.startswith("solana_"):
                return tid[len("solana_"):], {"source": "live", "url": url,
                                               "pool": (p.get("attributes") or {}).get("name")}
        return None, {"source": "live", "url": url, "error": "no solana pool matched"}

    def dex_token_market(self, mint):
        """Token-level market data from GeckoTerminal (CoinGecko's onchain
        API): price, FDV/mcap, 24h volume, 1h/24h price change. Used to
        enrich — and, if the main CoinGecko API is unreachable, to stand in
        for — the market section. Returns (market_dict|{}, meta)."""
        url = f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{mint}"
        cached = _cache_get(url)
        if cached is not None:
            data, meta = cached, {"source": "cache", "url": url}
        else:
            data, meta = None, {"source": "error", "error": "unreachable", "url": url}
            for attempt in range(self.retries):
                try:
                    req = urllib.request.Request(url, headers={
                        "User-Agent": "solana-dd-agent/1.0", "Accept": "application/json"})
                    with urllib.request.urlopen(req, timeout=self.timeout) as r:
                        data = json.loads(r.read().decode())
                    _cache_put(url, data)
                    meta = {"source": "live", "url": url}
                    break
                except Exception as e:
                    meta = {"source": "error", "error": f"{type(e).__name__}: {e}", "url": url}
                    time.sleep(min(2 ** attempt, 5))
        if not data:
            return {}, meta
        at = ((data.get("data") or {}).get("attributes") or {})
        def f(key):
            try:
                return float(at[key]) if at.get(key) is not None else None
            except (TypeError, ValueError):
                return None
        vol = at.get("volume_usd") or {}
        chg = at.get("price_change_percentage") or {}
        return {
            "name": at.get("name"), "symbol": at.get("symbol"),
            "price_usd": f("price_usd"), "fdv_usd": f("fdv_usd"),
            "market_cap_usd": f("market_cap_usd"),
            "volume_24h_usd": float(vol["h24"]) if vol.get("h24") else None,
            "change_1h_pct": float(chg["h1"]) if chg.get("h1") else None,
            "change_24h_pct": float(chg["h24"]) if chg.get("h24") else None,
        }, meta

    def dex_liquidity_usd(self, mint):
        """Sum of pool reserves (USD) for the token via GeckoTerminal
        (CoinGecko's DEX data product, free public API). Returns (usd|None, meta)."""
        url = f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{mint}/pools?page=1"
        cached = _cache_get(url)
        if cached is not None:
            data, meta = cached, {"source": "cache", "url": url}
        else:
            data, meta = None, {"source": "error", "error": "unreachable", "url": url}
            for attempt in range(self.retries):
                try:
                    req = urllib.request.Request(url, headers={
                        "User-Agent": "solana-dd-agent/1.0", "Accept": "application/json"})
                    with urllib.request.urlopen(req, timeout=self.timeout) as r:
                        data = json.loads(r.read().decode())
                    _cache_put(url, data)
                    meta = {"source": "live", "url": url}
                    break
                except Exception as e:
                    meta = {"source": "error", "error": f"{type(e).__name__}: {e}", "url": url}
                    time.sleep(min(2 ** attempt, 5))
        if not data:
            return None, meta
        total, pools = 0.0, []
        for p in data.get("data") or []:
            at = p.get("attributes") or {}
            try:
                res = float(at.get("reserve_in_usd") or 0)
            except (TypeError, ValueError):
                res = 0.0
            total += res
            pools.append({"name": at.get("name"), "reserve_usd": res,
                          "volume_24h_usd": (at.get("volume_usd") or {}).get("h24")})
        return (round(total, 2) if pools else None), {**meta, "pools": pools[:5]}

import urllib.parse  # noqa: E402
