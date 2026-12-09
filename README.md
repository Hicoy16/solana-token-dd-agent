# Solana Token DD Agent — "Why did it move? Should I trust it?"

**Superteam × CoinGecko "Long Tail" Hackathon — AI Agents track**

Paste a Solana token (mint address or symbol) and get a structured
due-diligence report in seconds:

- **Market story (CoinGecko core — two CoinGecko products):** from
  `/coins/{id}` (market_data, developer_data, community_data,
  ath_change_percentage), `/coins/solana/contract/{mint}`, `/search`, and
  `/search/trending`: price, 1h/24h/7d/30d movement, market cap + rank,
  volume, FDV, categories, trending status, ATH distance, developer &
  community stats — plus a **"why did it move?"** explainer with a stated
  mechanism: price deltas across 1h/24h/7d/30d × turnover (volume ÷ market
  cap) × DEX-vs-CEX volume share, separating volume-backed moves from
  thin-book artifacts and flagging relief rallies inside downtrends.
- **DEX liquidity (GeckoTerminal — CoinGecko's onchain API):** summed pool
  reserves vs market cap (the exit-slippage reality check) and pool-level
  24h volume; its token endpoint also backs up the market section if the
  main API is unreachable, so the report stays CoinGecko-sourced end to end.
- **Analyst onchain layer (with the hackathon Analyst key):** three more
  CoinGecko endpoints on the Pro host —
  `/onchain/networks/solana/tokens/{mint}` (DEX price, total reserve,
  coin-id resolution for bare mints),
  `/onchain/networks/solana/tokens/{mint}/pools` (pool reserves plus
  **24h buy/sell counts and unique traders**, feeding a buy/sell-pressure
  read in the movement explainer), and
  `/onchain/networks/solana/tokens/{mint}/top_holders` (ranked holders
  with % of supply, USD value, and labels — cross-checks the RPC
  concentration read and fills it when RPC largest-accounts fails).
  Without a key, every one of these degrades gracefully to the public
  tier + GeckoTerminal path.
- **On-chain facts (Solana RPC):** mint authority (renounced?), freeze
  authority, supply/decimals, Token-2022 detection, top-10/top-1 holder
  concentration, approximate token age.
- **Verdict:** a 0–100 trust score where **every deduction is a named,
  explained red flag** (mint authority active, freeze authority present,
  concentrated holders, thin liquidity, brand-new token, abnormal turnover…),
  plus the positives. It teaches, it doesn't just score.

Outputs: terminal report, **JSON** (`--json`, includes the agent's tool
trace — other agents can consume and audit it), **Telegram-style** message
(`--telegram`), and a **web UI** (`--serve`) with the same report rendered
for screenshots/sharing.

**It is an agent, not a script:** a goal-driven loop selects tools based on
what it has learned — resolve identity (pinned symbol map vs. spoof-prone
search, flagged when unpinned) → CoinGecko market fetch, falling back to
GeckoTerminal when the main API can't answer → liquidity → on-chain mint
parse, with holder/age tools only when the mint exists → risk assessment →
fact-bound narrative synthesis. Every decision lands in `agent_trace`.
An optional LLM backend (`LLM_API_KEY`/`LLM_BASE_URL`/`LLM_MODEL`,
OpenAI-compatible) can phrase the summary from the same tool facts under a
no-advice instruction; without it, a deterministic composer does — the
narrative can never invent a number either way.

> Due-diligence information only — not financial advice, no buy/sell
> recommendations.

### How this differs from RugCheck / Birdeye / DexScreener

Those tools score contracts or chart prices. This agent answers the two
questions a trader actually asks in a chat — *why did it move* (market
mechanism, not just a % number) and *should I trust it* (named,
weighted, explained flags) — in one paste, in a format (JSON + trace)
other agents can build on, with a failure-honesty rule the incumbents
don't advertise: **a network failure is reported as a data gap, never
dressed up as a rug verdict.**

## Quick start (zero dependencies)

Requires Python 3.10+. **No pip installs** — standard library only.

```bash
git clone <this-repo> && cd coingecko-agent

# Live report by symbol or mint address
python3 dd_agent.py bonk
python3 dd_agent.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263

# Machine-readable / shareable
python3 dd_agent.py jup --json
python3 dd_agent.py ray --telegram
python3 dd_agent.py bonk --html report.html

# Web UI
python3 dd_agent.py --serve 8000        # http://localhost:8000/?q=bonk

# Demo-safe offline mode (bundled fixtures, no network)
python3 dd_agent.py --offline bonk
python3 dd_agent.py --offline sketchy   # every rug lever switched on

# Tests (offline, deterministic)
python3 tests/test_agent.py
```

## CoinGecko API key (optional, recommended)

The public tier works keyless for the core endpoints. For the hackathon
Analyst key (or a free Demo key), copy the example env file:

```bash
cp .env.example .env   # then set COINGECKO_API_KEY=...
```

Key resolution: `COINGECKO_API_KEY` env first, then
`~/.coingecko/credentials` (path overridable via
`COINGECKO_API_KEY_FILE`). The key is read at runtime only and never
written to the repo — `.env.example` ships keyless. With a key present
the client defaults to the Analyst/Pro host (`pro-api.coingecko.com` +
`x-cg-pro-api-key`), unlocking the onchain endpoints above; set
`COINGECKO_PRO=0` for a Demo key (public host + `x-cg-demo-api-key`).
The report's `sources` block records the active plan and key origin
(never the key). A 90-second file cache + backoff on 429/5xx + a
circuit breaker keep rate limits and flaky networks from killing a run;
stale cache is served rather than failing.

## Architecture

```
query (mint | symbol)
        │
        ├─ CoinGecko  /coins/{id} · /coins/solana/contract/{mint}
        │             /search · /search/trending        → market story
        ├─ CoinGecko Analyst (key) /onchain/networks/solana/tokens/{mint}
        │             /pools · /top_holders   → DEX flow + labeled holders
        ├─ GeckoTerminal /networks/solana/tokens/{mint}/pools
        │                                                  → DEX liquidity (keyless fallback)
        └─ Solana RPC getAccountInfo (SPL mint parse) · getTokenSupply
                      getTokenLargestAccounts · getSignaturesForAddress
                                                           → on-chain facts
        │
   risk.py  named red flags + positives → trust score 0–100 + verdict
            movement explainer (volume-backed vs thin-book, trend context)
        │
   report.py terminal · JSON · Telegram · HTML/web UI
```

| File | Role |
|---|---|
| `agent.py` | Agent loop: tool selection, trace, fact-bound synthesis |
| `dd_agent.py` | CLI + web server + orchestration |
| `eval.py` | Score calibration: separation + monotonicity checks, weight table |
| `coingecko.py` | CoinGecko/GeckoTerminal client (cache, backoff, key handling) |
| `solana_rpc.py` | Solana RPC client (endpoint fallback, circuit breaker, SPL mint parser) |
| `risk.py` | Risk engine + movement explainer |
| `report.py` | Report assembly + 4 renderers |
| `fixtures/` | Bundled demo snapshots (bonk, jup, sketchy) |
| `samples/` | Captured sample outputs |
| `tests/` | Offline unit tests (risk engine, mint parsing, renderers) |

### Score calibration (not vibes)

`python3 eval.py` proves the score behaves like a measurement:
separation (established structures 85–93 vs. rug-pattern 0) and
monotonicity (switching on any single rug lever — mint authority, freeze
authority, 85% concentration, 0.2-day age, $1k liquidity, Token-2022 —
strictly lowers the score, by exactly its published weight). Weights:
mint-not-found −60 · mint authority −25 · freeze −20 · extreme
concentration −25 · high −15 · moderate −7 · single-wallet ≥25% −10 ·
holder data unverified −7 · brand-new −15 (only on a complete signature
history — a capped-pagination lower bound never reads as "new"; the
CoinGecko ATH date floors the age for busy tokens) · thin liquidity
−15/−7 (ratio vs market cap, or absolute depth when unlisted) · no
market cap −8 · data gap −10/source · abnormal turnover −6 ·
Token-2022 −5 · no dev activity −3 · unpinned symbol −3. Full table:
`samples/eval.txt`.

### Design decisions judges may care about

- **Failure honesty:** an unreachable RPC/CoinGecko is reported as a *data
  gap*, never as a token verdict. "Mint not found" is only claimed when the
  RPC actually answered. (This bug class — network failure masquerading as
  a rug signal — is exactly what a DD tool must not do.)
- **Every deduction is named and explained**, with the caveat that
  pool/exchange wallets inflate holder concentration.
- **Demo resilience:** offline fixtures + cache + circuit breakers mean the
  3-minute demo survives a network hiccup; live mode is one flag away.
- **Read-only & keyless on-chain:** no wallet, no signing, no transactions.

## Sample output (abridged, `--offline sketchy`)

```
TRUST SCORE: 0/100
VERDICT: EXTREME RISK — classic rug/scam structure; avoid unless you can verify the flags away
  [HIGH] Mint authority NOT renounced (-25)
  [HIGH] Freeze authority present (-20)
  [CRITICAL] Extreme holder concentration (top 10 hold 87.5%) (-25)
  [HIGH] Single wallet holds 38.0% (-10)
  [HIGH] Brand-new token (~0.4 days old) (-15)
  [HIGH] Thin liquidity vs market cap (1.1%) (-15)
```

Full samples: `samples/` — `live-bonk.*`, `live-jup.*`, and
`live-sketchy.*` are real Analyst-key runs captured 9 Dec 2026
(terminal + JSON + HTML); the rest are offline-fixture captures.

## Screenshots

See `screenshots/README.md` for the exact capture list. Planned shots:

1. Web UI — BONK report (score card + market + on-chain panels)
2. Web UI — sketchy token (red-flag wall)
3. Terminal — live run by mint address
4. Telegram-format output

![Web UI report](screenshots/web-bonk.png)
![Red flags](screenshots/web-sketchy.png)

## Roadmap

- Token-2022 extension decoding (transfer fees, permanent delegate, hooks)
- Top-holder identity labels (known pools/exchanges vs insiders)
- Watchlist mode: re-score on a schedule, alert on authority/liquidity changes
- Telegram bot wrapper around `--telegram` output

## License

MIT
