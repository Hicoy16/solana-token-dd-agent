# Demo script — 3 minutes (Superteam × CoinGecko, AI Agents track)

**Setup before recording:** terminal in the repo root, font ≥16pt, browser
open at `http://localhost:8000/?q=bonk` (run `python3 dd_agent.py --serve 8000`
first). If venue Wi-Fi is unreliable, every step also works with
`--offline` — say so on camera; it's a feature, not a fallback apology.

---

**[0:00–0:25] The problem**
> "Solana launches thousands of tokens a day. A trader sees one pumping and
> has two questions: why did it move, and should I trust it? Answering that
> today means five tabs — CoinGecko, a DEX screener, an explorer, holder
> lists. This agent answers both in one paste."

**[0:25–1:10] Established token, live**
Type: `python3 dd_agent.py bonk`
> "BONK, live. CoinGecko gives the market story — price, 24h/7d/30d,
> market cap, rank, trending status. GeckoTerminal adds real DEX pool
> liquidity. Solana RPC reads the mint itself: authority renounced, no
> freeze authority, holder concentration, token age. The movement
> explainer tells me whether the move is volume-backed or a thin-book
> artifact — that's the 'why did it move' answer, with evidence."

Point at: trust score, movement bullets, on-chain panel.

**[1:10–1:55] The rug pattern**
Type: `python3 dd_agent.py --offline sketchy`
> "Now the opposite. This fixture switches on every classic rug lever, so
> the demo is deterministic. Mint authority active — unlimited dilution.
> Freeze authority — holders can be locked out of selling. Top ten wallets
> hold 87%. Four-tenths of a day old. Liquidity is 1% of market cap.
> Score zero, and every deduction is named and explained — the report
> teaches a new trader what to look for, it doesn't just flash red."

**[1:55–2:25] Paste-a-mint + outputs**
Type: `python3 dd_agent.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --telegram`
> "It takes a raw mint address too — that's how tokens actually circulate
> in chats. Same report as a Telegram-ready message, as JSON for other
> agents to consume, and as this web UI."

Switch to browser tab, refresh `?q=jup`.
> "Jupiter: mid-range score, and the flags are honest — concentration is
> flagged with the caveat that pool wallets inflate it."

**[2:25–3:00] Agent + engineering + close**
Scroll to the agent trace at the bottom of the report.
> "This is an agent loop, not a script: it resolves identity — pinned
> symbols are spoof-safe, search resolutions get flagged — picks its
> tools, falls back from CoinGecko's main API to GeckoTerminal, its
> onchain sibling, and only runs holder checks when the mint exists.
> Every decision is in this trace, and the JSON carries it too, so other
> agents can audit the verdict. The score is calibrated — `eval.py`
> proves every rug lever strictly lowers it by its published weight.
> And the design rule I care most about: if the network fails, the
> report says 'data unavailable' — it never dresses a timeout up as a
> rug verdict. Zero dependencies, tests included. One paste: why it
> moved, and whether to trust it."

---

## Screenshots to capture (for README + submission)

1. `screenshots/web-bonk.png` — web UI, BONK report, score card visible.
2. `screenshots/web-sketchy.png` — web UI `?q=sketchy&offline=1`, red-flag wall.
3. `screenshots/terminal-live.png` — terminal live run by mint address.
4. `screenshots/telegram.png` — `--telegram` output pasted into a chat mock.

## Video checklist

- [ ] ≤3:00 total, 1080p, captions on
- [ ] First 5 seconds show the product, not a title card
- [ ] Live run visible (or `--offline` explicitly narrated)
- [ ] Repo URL + "built for Superteam × CoinGecko Long Tail" end card
- [ ] No wallet keys / .env contents on screen
