"""Report assembly + renderers (terminal, Telegram-style, HTML, JSON)."""
import html, json
from risk import assess, explain_movement, _fmt_usd

def build_report(query, market, chain, sources):
    risk = assess(market, chain)
    return {
        "query": query,
        "token": {
            "name": market.get("name"), "symbol": market.get("symbol"),
            "coingecko_id": market.get("id"), "mint": chain.get("mint"),
            "categories": market.get("categories", []),
        },
        "market": market,
        "onchain": chain,
        "movement_explanation": explain_movement(market),
        "risk": risk,
        "sources": sources,
        "disclaimer": "Due-diligence information only, not financial advice. Verify top holders and liquidity on-chain before any decision.",
    }

def _pct(x):
    return f"{x:+.2f}%" if isinstance(x, (int, float)) else "n/a"

def render_text(r):
    m, c, risk = r["market"], r["onchain"], r["risk"]
    L = []
    L.append("=" * 64)
    L.append(f"  {r['token']['name'] or 'Unknown'} ({(r['token']['symbol'] or '?').upper()}) — Solana Token DD Report")
    L.append(f"  Mint: {r['token']['mint']}")
    L.append("=" * 64)
    L.append(f"\nTRUST SCORE: {risk['trust_score']}/100")
    L.append(f"VERDICT: {risk['verdict']}")
    if r.get("narrative"):
        L.append(f"\nAGENT SUMMARY: {r['narrative']}")
    L.append("\n-- Market (CoinGecko) --")
    L.append(f"  Price: {_fmt_usd(m.get('price_usd'))}   24h: {_pct(m.get('change_24h_pct'))}   7d: {_pct(m.get('change_7d_pct'))}   30d: {_pct(m.get('change_30d_pct'))}")
    L.append(f"  Market cap: {_fmt_usd(m.get('market_cap_usd'))} (rank #{m.get('rank') or 'n/a'})   24h volume: {_fmt_usd(m.get('volume_24h_usd'))}")
    L.append(f"  Liquidity (visible DEX): {_fmt_usd(m.get('liquidity_usd'))}   FDV: {_fmt_usd(m.get('fdv_usd'))}")
    if m.get("dex_buys_24h") is not None:
        L.append(f"  DEX flow 24h (CoinGecko Analyst pools): {m.get('dex_buys_24h'):,} buys / {m.get('dex_sells_24h'):,} sells"
                 f" · {m.get('dex_unique_traders_24h') or 'n/a'} unique traders · {m.get('dex_pool_count') or 'n/a'} pools")
    L.append(f"  Categories: {', '.join(m.get('categories') or []) or 'n/a'}   Trending: {'YES' if m.get('trending') else 'no'}")
    L.append("\n-- Why did it move? --")
    for b in r["movement_explanation"]:
        L.append(f"  - {b}")
    L.append("\n-- On-chain (Solana RPC) --")
    if not c.get("mint"):
        L.append("  No Solana mint resolved — on-chain checks skipped.")
    elif c.get("unreachable"):
        L.append("  RPC unreachable — on-chain checks unavailable this run (not evidence about the token).")
    else:
        L.append(f"  Mint authority: {c.get('mint_authority') or 'RENOUNCED'}")
        L.append(f"  Freeze authority: {c.get('freeze_authority') or 'none'}")
    if c.get("mint") and not c.get("unreachable"):
        L.append(f"  Supply: {c.get('supply_ui')} (decimals {c.get('decimals')})   Token-2022: {'yes' if c.get('is_token_2022') else 'no'}")
        L.append(f"  Top-10 holders: {c.get('top10_share_pct', 'n/a')}% of supply   Top-1: {c.get('top1_share_pct', 'n/a')}%")
        if c.get("cg_top_holders"):
            top = c["cg_top_holders"][:3]
            desc = "; ".join(f"#{h.get('rank')} {h.get('percentage')}%"
                             + (f" [{h['label']}]" if h.get("label") else "")
                             for h in top)
            L.append(f"  CoinGecko Analyst top holders: {desc} · {c.get('cg_labeled_top10', 0)}/10 labeled")
        L.append(f"  Token age (approx): {c.get('age_days_approx', 'n/a')} days")
    L.append("\n-- Red flags --")
    if risk["red_flags"]:
        for f in risk["red_flags"]:
            L.append(f"  [{f['severity'].upper()}] {f['name']} (-{f['deduct']})")
            L.append(f"      {f['detail']}")
    else:
        L.append("  None triggered.")
    L.append("\n-- Positives --")
    for p in risk["positives"] or [{"name": "None recorded", "detail": ""}]:
        L.append(f"  + {p['name']}" + (f" — {p['detail']}" if p["detail"] else ""))
    if r.get("agent_trace"):
        L.append("\n-- Agent trace (tool decisions) --")
        for s in r["agent_trace"]:
            L.append(f"  {s['step']}. {s['tool']}: {s['decision']} -> {s['outcome']}")
    L.append(f"\nSources: {json.dumps(r['sources'])}")
    L.append(r["disclaimer"])
    return "\n".join(L)

def render_telegram(r):
    m, c, risk = r["market"], r["onchain"], r["risk"]
    bar = "█" * round(risk["trust_score"] / 10) + "░" * (10 - round(risk["trust_score"] / 10))
    L = [f"🔎 *{(r['token']['symbol'] or '?').upper()} DD — {r['token']['name'] or ''}*",
         f"Trust: `{bar}` {risk['trust_score']}/100",
         f"Verdict: {risk['verdict']}",
         f"Price {_fmt_usd(m.get('price_usd'))} ({_pct(m.get('change_24h_pct'))} 24h) · MCap {_fmt_usd(m.get('market_cap_usd'))} · Vol {_fmt_usd(m.get('volume_24h_usd'))}",
         f"Mint auth: {'RENOUNCED ✅' if c.get('mint_authority_renounced') else 'ACTIVE ⚠️'} · Freeze: {'PRESENT ⚠️' if c.get('freeze_authority_present') else 'none ✅'}",
         f"Top-10 holders: {c.get('top10_share_pct', 'n/a')}% · Age ~{c.get('age_days_approx', 'n/a')}d"]
    for f in risk["red_flags"][:5]:
        L.append(f"🚩 [{f['severity']}] {f['name']}")
    L.append("Why it moved: " + " ".join(r["movement_explanation"][:2]))
    L.append(f"`{r['token']['mint']}`")
    L.append("_Not financial advice._")
    return "\n".join(L)

def render_html(r):
    m, c, risk = r["market"], r["onchain"], r["risk"]
    e = html.escape
    flags = "".join(f'<div class="flag {f["severity"]}"><b>[{f["severity"].upper()}] {e(f["name"])}</b> (-{f["deduct"]})<br>{e(f["detail"])}</div>' for f in risk["red_flags"]) or "<p>None triggered.</p>"
    pos = "".join(f"<li><b>{e(p['name'])}</b> — {e(p['detail'])}</li>" for p in risk["positives"])
    move = "".join(f"<li>{e(b)}</li>" for b in r["movement_explanation"])
    score = risk["trust_score"]
    color = "#16a34a" if score >= 80 else "#ca8a04" if score >= 60 else "#ea580c" if score >= 40 else "#dc2626"
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(r['token']['name'] or 'Token')} DD</title>
<style>body{{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;background:#0b1020;color:#e5e7eb}}
.card{{background:#141a2e;border:1px solid #26304d;border-radius:14px;padding:1.2rem;margin:1rem 0}}
.score{{font-size:3rem;font-weight:800;color:{color}}} .flag{{border-left:4px solid #888;padding:.5rem .8rem;margin:.5rem 0;background:#1b2340}}
.flag.critical,.flag.high{{border-color:#dc2626}} .flag.medium{{border-color:#ca8a04}} .flag.low{{border-color:#64748b}}
code{{background:#0b1020;padding:.1rem .3rem;border-radius:4px}} a{{color:#7dd3fc}} input{{padding:.6rem;width:70%;border-radius:8px;border:1px solid #334155;background:#0b1020;color:#fff}}
button{{padding:.6rem 1rem;border-radius:8px;border:0;background:#2563eb;color:#fff;cursor:pointer}}</style></head><body>
<h1>Solana Token DD Agent</h1><p>Why did it move — and should you trust it? CoinGecko market data + Solana on-chain facts + named red flags.</p>
<form method="get" action="/"><input name="q" placeholder="Paste a Solana mint address or symbol (e.g. BONK)" value="{e(r['query'] or '')}"><button>Run DD</button></form>
<div class="card"><div class="score">{score}/100</div><b>{e(r['token']['name'] or 'Unknown')} ({e((r['token']['symbol'] or '?').upper())})</b><br>
Mint: <code>{e(r['token']['mint'] or '')}</code><br>Verdict: {e(risk['verdict'])}<br><br>{e(r.get('narrative') or '')}</div>
<div class="card"><h2>Market (CoinGecko)</h2><p>Price {_fmt_usd(m.get('price_usd'))} · 24h {_pct(m.get('change_24h_pct'))} · 7d {_pct(m.get('change_7d_pct'))} · 30d {_pct(m.get('change_30d_pct'))}<br>
Market cap {_fmt_usd(m.get('market_cap_usd'))} (rank #{m.get('rank') or 'n/a'}) · Volume {_fmt_usd(m.get('volume_24h_usd'))} · Liquidity {_fmt_usd(m.get('liquidity_usd'))}<br>
Categories: {e(', '.join(m.get('categories') or []) or 'n/a')} · Trending: {'YES' if m.get('trending') else 'no'}</p>
<h3>Why did it move?</h3><ul>{move}</ul></div>
<div class="card"><h2>On-chain (Solana RPC)</h2><p>Mint authority: {e(str(c.get('mint_authority') or 'RENOUNCED'))}<br>
Freeze authority: {e(str(c.get('freeze_authority') or 'none'))}<br>Supply: {c.get('supply_ui')} · Top-10: {c.get('top10_share_pct','n/a')}% · Top-1: {c.get('top1_share_pct','n/a')}% · Age ~{c.get('age_days_approx','n/a')} days</p></div>
<div class="card"><h2>Red flags</h2>{flags}<h3>Positives</h3><ul>{pos}</ul></div>
<p><small>{e(r['disclaimer'])} Sources: {e(json.dumps(r['sources']))}</small></p></body></html>"""
