#!/usr/bin/env python3
"""Solana Token DD Agent — "why did it move + should I trust it?"

Usage:
  python3 dd_agent.py <mint-address|symbol> [--json] [--telegram] [--html out.html]
  python3 dd_agent.py --offline bonk          # bundled fixture (demo-safe)
  python3 dd_agent.py --serve 8000            # web UI on http://localhost:8000

Data: CoinGecko (market) + Solana public RPC (on-chain). Stdlib only.
Set COINGECKO_API_KEY in .env / environment for the Analyst key (optional).
"""
import argparse, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coingecko import CoinGecko
from solana_rpc import SolanaRPC, is_probable_mint
from report import build_report, render_text, render_telegram, render_html

# Well-known symbol -> (coingecko_id, mint) shortcuts for the demo path.
KNOWN = {
    "sol": ("solana", "So11111111111111111111111111111111111111112"),
    "bonk": ("bonk", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"),
    "jup": ("jupiter-exchange-solana", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"),
    "ray": ("raydium", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"),
    "wif": ("dogwifcoin", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"),
    "pyth": ("pyth-network", "HZ1JovNiVvGrGNiiYvEixVrjjG58xa6uRKdZyPj1XJdZ"),
}

def load_dotenv():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        for line in open(p):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    except FileNotFoundError:
        pass

def market_from_cg(data, trending_ids):
    if not data:
        return {}
    md = data.get("market_data") or {}
    def usd(key):
        v = md.get(key) or {}
        return v.get("usd") if isinstance(v, dict) else None
    # Visible DEX liquidity: sum of ticker converted volumes is volume, not depth;
    # CoinGecko tickers carry bid/ask spread + trust; we approximate depth from
    # tickers' `converted_last` liquidity proxy field when present, else None.
    liq = None
    tickers = data.get("tickers") or []
    depth = sum((t.get("converted_last") or {}).get("usd", 0) for t in tickers if t.get("trust_score") == "green")
    # (converted_last is price; depth proxy below uses volume-weighted spread instead)
    liq = None
    spreads = [t.get("bid_ask_spread_percentage") for t in tickers if isinstance(t.get("bid_ask_spread_percentage"), (int, float))]
    dev = data.get("developer_data") or {}
    com = data.get("community_data") or {}
    return {
        "id": data.get("id"), "name": data.get("name"), "symbol": data.get("symbol"),
        "price_usd": usd("current_price"), "market_cap_usd": usd("market_cap"),
        "fdv_usd": usd("fully_diluted_valuation"), "volume_24h_usd": usd("total_volume"),
        "liquidity_usd": liq,
        "rank": data.get("market_cap_rank") or md.get("market_cap_rank"),
        "change_1h_pct": md.get("price_change_percentage_1h_in_currency", {}).get("usd") if isinstance(md.get("price_change_percentage_1h_in_currency"), dict) else None,
        "change_24h_pct": md.get("price_change_percentage_24h"),
        "change_7d_pct": md.get("price_change_percentage_7d"),
        "change_30d_pct": md.get("price_change_percentage_30d"),
        "ath_change_pct": (md.get("ath_change_percentage") or {}).get("usd"),
        "ath_date": (md.get("ath_date") or {}).get("usd"),
        "categories": data.get("categories") or [],
        "trending": data.get("id") in trending_ids,
        "avg_bid_ask_spread_pct": round(sum(spreads) / len(spreads), 3) if spreads else None,
        "developer": {"stars": dev.get("stars"), "forks": dev.get("forks"),
                      "subscribers": dev.get("subscribers"), "commit_count_4w": dev.get("commit_count_4_weeks")},
        "community": {"twitter_followers": com.get("twitter_followers"),
                      "telegram_users": com.get("telegram_channel_user_count"),
                      "reddit_subscribers": com.get("reddit_subscribers")},
        "homepage": ((data.get("links") or {}).get("homepage") or [None])[0],
        "description_en": ((data.get("description") or {}).get("en") or "")[:400],
    }

def run_dd(query, offline=False):
    load_dotenv()
    if offline:
        fx = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", f"{query.lower()}.json")
        with open(fx) as f:
            blob = json.load(f)
        r = build_report(query, blob["market"], blob["chain"],
                         {"mode": "offline-fixture", "fixture": os.path.basename(fx),
                          "note": "Bundled sample data for demo resilience; live mode hits CoinGecko + Solana RPC."})
        from agent import Agent
        r["agent_trace"] = [{"step": 1, "tool": "load_fixture",
                             "decision": "offline mode: bundled snapshot instead of live tools",
                             "outcome": os.path.basename(fx)},
                            {"step": 2, "tool": "assess_risk",
                             "decision": "named-flag engine over fixture facts",
                             "outcome": f"score={r['risk']['trust_score']}"}]
        r["narrative"] = Agent()._compose({"token": r["token"], "market": r["market"],
                                           "onchain": r["onchain"], "risk": r["risk"],
                                           "movement": r["movement_explanation"]})
        return r
    from agent import Agent
    return Agent().run(query)

def serve(port):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlparse, parse_qs
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            qs = parse_qs(urlparse(self.path).query)
            q = (qs.get("q") or ["bonk"])[0]
            offline = (qs.get("offline") or ["0"])[0] == "1"
            try:
                r = run_dd(q, offline=offline)
                body = render_html(r).encode()
            except Exception as e:
                body = f"<h1>Error</h1><pre>{e}</pre><p>Try ?q=bonk&offline=1 for the demo fixture.</p>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a):
            pass
    print(f"DD Agent web UI: http://localhost:{port}/  (try ?q=bonk&offline=1)")
    HTTPServer(("0.0.0.0", port), H).serve_forever()

def main():
    ap = argparse.ArgumentParser(description="Solana Token DD Agent (CoinGecko + Solana RPC)")
    ap.add_argument("query", nargs="?", help="Solana mint address or token symbol")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--telegram", action="store_true", help="Telegram-style formatted output")
    ap.add_argument("--html", metavar="FILE", help="also write an HTML report")
    ap.add_argument("--offline", action="store_true", help="use bundled fixture (bonk|jup|sketchy)")
    ap.add_argument("--serve", type=int, metavar="PORT", help="run the web UI")
    a = ap.parse_args()
    if a.serve:
        serve(a.serve)
        return
    if not a.query:
        ap.error("give a mint address or symbol, or use --serve")
    r = run_dd(a.query, offline=a.offline)
    if a.html:
        open(a.html, "w").write(render_html(r))
    if a.json:
        print(json.dumps(r, indent=2, default=str))
    elif a.telegram:
        print(render_telegram(r))
    else:
        print(render_text(r))

if __name__ == "__main__":
    main()
