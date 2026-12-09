"""CoinGecko client: public tier by default, Analyst/Demo key via env.

Design notes
------------
- Reads COINGECKO_API_KEY from the environment. If set, sends it as the
  `x-cg-pro-api-key` (Analyst/Pro) header and uses the pro host when
  COINGECKO_PRO=1; otherwise the public host with `x-cg-demo-api-key`.
  The free public tier works with no key at all for the endpoints used here.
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

class CoinGecko:
    def __init__(self, api_key=None, pro=None, timeout=8, retries=2):
        self.key = api_key if api_key is not None else os.environ.get("COINGECKO_API_KEY", "").strip()
        self.pro = (os.environ.get("COINGECKO_PRO", "") == "1") if pro is None else pro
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
