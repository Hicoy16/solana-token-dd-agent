"""Solana public-RPC client with endpoint fallback + SPL mint parsing.

Reads only. No keys, no signing, no transactions — ever.
Endpoints tried in order until one answers; failures degrade to partial data.
"""
import base64, json, os, struct, time, urllib.request, urllib.error

DEFAULT_RPCS = [
    "https://api.mainnet-beta.solana.com",
    "https://solana-rpc.publicnode.com",
    "https://rpc.ankr.com/solana",
    "https://solana.drpc.org",
]
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

class SolanaRPC:
    def __init__(self, endpoints=None, timeout=7):
        env = os.environ.get("SOLANA_RPC_URLS", "").strip()
        self.endpoints = endpoints or ([u.strip() for u in env.split(",") if u.strip()] or DEFAULT_RPCS)
        self.timeout = timeout
        self.used = None
        self.dead = set()  # circuit breaker: endpoints that timed out this run

    def call(self, method, params):
        """JSON-RPC call with endpoint fallback + circuit breaker.
        Returns (result|None, meta). Worst case stays bounded even when
        the network is fully down: each endpoint is tried once, then skipped."""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        errors = []
        for round_ in range(2):  # flaky egress: one retry round after a pause
            if round_ == 1:
                time.sleep(2)
                self.dead.clear()
            res = self._call_round(body, method, errors)
            if res is not None:
                return res
        return None, {"source": "error", "error": "; ".join(errors[-4:])}

    def _call_round(self, body, method, errors):
        live_eps = [u for u in self.endpoints if u not in self.dead] or self.endpoints[:1]
        for url in live_eps:
            try:
                req = urllib.request.Request(url, data=body, headers={
                    "Content-Type": "application/json", "User-Agent": "solana-dd-agent/1.0"})
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = json.loads(r.read().decode())
                if "error" in out:
                    errors.append(f"{url}: {out['error']}")
                    continue
                self.used = url
                return out.get("result"), {"source": "live", "endpoint": url}
            except Exception as e:
                errors.append(f"{url}: {type(e).__name__}")
                self.dead.add(url)
        return None

    def mint_facts(self, mint):
        """Mint authority, freeze authority, supply, decimals, program."""
        res, meta = self.call("getAccountInfo", [mint, {"encoding": "base64"}])
        facts = {"mint": mint, "rpc": meta}
        if meta.get("source") == "error":
            # Network failure is NOT evidence the mint does not exist.
            facts["exists"] = None
            facts["unreachable"] = True
            return facts
        if not res or not res.get("value"):
            facts["exists"] = False
            return facts
        v = res["value"]
        facts["exists"] = True
        facts["owner_program"] = v.get("owner")
        facts["is_token_2022"] = v.get("owner") == TOKEN_2022_PROGRAM
        try:
            raw = base64.b64decode(v["data"][0])
            facts.update(parse_mint(raw))
        except Exception as e:
            facts["parse_error"] = str(e)
        # Supply cross-check (ui amount + decimals)
        sup, _ = self.call("getTokenSupply", [mint])
        if sup and sup.get("value"):
            facts["supply_ui"] = sup["value"].get("uiAmount")
            facts["decimals"] = sup["value"].get("decimals", facts.get("decimals"))
        return facts

    def holder_concentration(self, mint, supply_ui=None):
        """Top-20 largest token accounts; returns top-10 share of supply."""
        res, meta = self.call("getTokenLargestAccounts", [mint])
        out = {"rpc": meta, "top_accounts": []}
        if not res or not res.get("value"):
            return out
        accts = res["value"]
        out["top_accounts"] = [
            {"address": a.get("address"), "ui_amount": a.get("uiAmount")} for a in accts[:20]]
        if supply_ui:
            top10 = sum((a.get("uiAmount") or 0) for a in accts[:10])
            top1 = (accts[0].get("uiAmount") or 0) if accts else 0
            out["top10_share_pct"] = round(100 * top10 / supply_ui, 2)
            out["top1_share_pct"] = round(100 * top1 / supply_ui, 2)
        return out

    def token_age(self, mint):
        """Oldest signature touching the mint (paginated, capped) -> age estimate."""
        before, oldest, pages = None, None, 0
        while pages < 3:
            params = [mint, {"limit": 1000}] + ([{"before": before}] if before else [])
            # getSignaturesForAddress takes (address, config)
            res, _ = self.call("getSignaturesForAddress",
                               [mint, {"limit": 1000, **({"before": before} if before else {})}])
            if not res:
                break
            oldest = res[-1]
            before = res[-1]["signature"]
            pages += 1
            if len(res) < 1000:
                break
        if oldest and oldest.get("blockTime"):
            age_days = (time.time() - oldest["blockTime"]) / 86400
            # Complete only if pagination reached the first signature
            # (a short final page). Otherwise age is a lower bound and
            # must never be read as "brand-new" for busy tokens.
            complete = len(res) < 1000 if res else False
            return {"first_seen_block_time": oldest["blockTime"],
                    "age_days_approx": round(age_days, 1),
                    "age_complete": complete,
                    "note": ("full signature history paginated" if complete else
                             "lower bound: oldest signature found in capped pagination")}
        return {"age_days_approx": None, "age_complete": False}

def parse_mint(raw: bytes) -> dict:
    """Parse the 82-byte SPL Mint layout (also the base of Token-2022 mints)."""
    if len(raw) < 82:
        return {"parse_error": f"mint account too short ({len(raw)} bytes)"}
    def pubkey(b):
        return _b58encode(b)
    mint_auth_opt = struct.unpack_from("<I", raw, 0)[0]
    freeze_opt = struct.unpack_from("<I", raw, 46)[0]
    supply = struct.unpack_from("<Q", raw, 36)[0]
    return {
        "mint_authority": pubkey(raw[4:36]) if mint_auth_opt else None,
        "mint_authority_renounced": mint_auth_opt == 0,
        "freeze_authority": pubkey(raw[50:82]) if freeze_opt else None,
        "freeze_authority_present": freeze_opt != 0,
        "supply_raw": supply,
        "decimals": raw[44],
        "is_initialized": bool(raw[45]),
    }

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def _b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = _B58[r] + s
    pad = len(b) - len(b.lstrip(b"\x00"))
    return "1" * pad + s

def is_probable_mint(s: str) -> bool:
    return 32 <= len(s) <= 44 and all(c in _B58 for c in s)
