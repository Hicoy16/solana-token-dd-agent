# Superteam submission — copy-paste pack

Listing: https://superteam.fun/earn/listing/long-tail-ai-agents-with-coingecko-data/
Track: AI Agents · Submit by 14 Dec 2026 (closes 15 Dec 23:59 UTC) · Results 22 Dec

## Title
Solana Token DD Agent — "Why did it move? Should I trust it?"

## One-liner
Paste a Solana mint and get a due-diligence verdict in seconds: CoinGecko
market story + on-chain rug checks + a calibrated trust score where every
deduction is a named, explained red flag.

## Description (paste into the submission form)

Solana launches thousands of tokens a day. A trader who sees one pumping
asks two questions — why did it move, and should I trust it? — and today
answers them across five tabs. This agent answers both from one paste.

**How it works.** A goal-driven agent loop resolves the token (pinned
symbol map for spoof-safety; search resolutions are flagged as unpinned),
then selects tools based on what it learns: CoinGecko market data
(`/coins/{id}`, `/coins/solana/contract/{mint}`, `/search/trending` —
price, 1h/24h/7d/30d, market cap/rank, categories, ATH distance,
developer/community stats), GeckoTerminal DEX liquidity and pool volume
(CoinGecko's onchain API, also the market fallback), and Solana RPC
on-chain facts (mint authority, freeze authority, supply, Token-2022,
top-10/top-1 holder concentration, token age). The movement explainer
uses a stated mechanism — price deltas × turnover × DEX/CEX volume share
— to separate volume-backed moves from thin-book artifacts. The verdict
is a 0–100 trust score with published weights; `eval.py` proves
separation (established 85–93 vs rug-pattern 0) and monotonicity (every
rug lever strictly lowers the score). Every tool decision is recorded in
an agent trace, included in the JSON output for other agents to audit.

**Design rule:** a network failure is reported as a data gap, never
dressed up as a rug verdict — and a token that can't be verified gets an
explicit INSUFFICIENT DATA verdict instead of a flattering score.

**Outputs:** CLI, JSON (with trace), Telegram format, web UI. Python
stdlib only — zero installs. Offline fixtures + cache + circuit breakers
keep the demo alive on bad networks. Read-only: no wallet, no signing.

## Links to fill in at submission
- GitHub repo: <paste public repo URL after push>
- Live demo: <hosted URL if deployed, else repo + `python3 dd_agent.py --serve 8000`>
- Demo video (≤3 min): <paste video URL>
- Screenshots: in repo `screenshots/` (web-bonk.png, web-sketchy.png)

## Human checklist (in order)
1. [ ] CoinGecko Analyst API key claim form — closes **12 Dec 2026 23:59 UTC**
       (key goes into `.env` as COINGECKO_API_KEY, COINGECKO_PRO=1)
2. [ ] Create GitHub account → create public repo → push this folder
3. [ ] Create Superteam Earn account (wallet connect)
4. [ ] Record ≤3-min demo video (script: demo-script.md) → upload (YouTube/Loom)
5. [ ] Submit on the listing by **14 Dec 2026** with repo + video + screenshots
6. [ ] (Optional) Deploy web UI to a free host for a live link
