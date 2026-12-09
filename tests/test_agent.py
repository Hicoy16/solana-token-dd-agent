"""Offline unit tests: risk engine, mint parsing, renderers, fixtures.
Run: python3 -m pytest tests/ -q   (or: python3 tests/test_agent.py)"""
import json, os, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from risk import assess, explain_movement
from solana_rpc import parse_mint, is_probable_mint
from dd_agent import run_dd
from report import render_text, render_telegram, render_html

def _mint_bytes(mint_auth=True, freeze=False):
    raw = bytearray(82)
    struct.pack_into("<I", raw, 0, 1 if mint_auth else 0)
    raw[4:36] = b"\x01" * 32
    struct.pack_into("<Q", raw, 36, 1_000_000)
    raw[44] = 6; raw[45] = 1
    struct.pack_into("<I", raw, 46, 1 if freeze else 0)
    raw[50:82] = b"\x02" * 32
    return bytes(raw)

def test_parse_mint_renounced():
    f = parse_mint(_mint_bytes(mint_auth=False))
    assert f["mint_authority_renounced"] is True and f["mint_authority"] is None
    assert f["supply_raw"] == 1_000_000 and f["decimals"] == 6

def test_parse_mint_active_authorities():
    f = parse_mint(_mint_bytes(mint_auth=True, freeze=True))
    assert f["mint_authority"] and f["freeze_authority_present"] is True

def test_sketchy_scores_low():
    r = run_dd("sketchy", offline=True)
    assert r["risk"]["trust_score"] < 40, r["risk"]
    names = " ".join(f["name"] for f in r["risk"]["red_flags"])
    assert "Mint authority NOT renounced" in names and "Freeze authority" in names
    assert "concentration" in names and "Brand-new" in names

def test_bonk_scores_high():
    r = run_dd("bonk", offline=True)
    assert r["risk"]["trust_score"] >= 80, r["risk"]
    assert r["movement_explanation"]

def test_jup_mid():
    r = run_dd("jup", offline=True)
    assert 55 <= r["risk"]["trust_score"] <= 100

def test_renderers():
    r = run_dd("bonk", offline=True)
    assert "TRUST SCORE" in render_text(r)
    assert "Trust:" in render_telegram(r)
    assert "<html" in render_html(r)
    json.dumps(r)  # JSON-serialisable

def test_mint_detection():
    assert is_probable_mint("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")
    assert not is_probable_mint("BONK")

def test_age_lower_bound_not_brand_new():
    # Capped pagination (age_complete=False): a 0.1d lower bound on a busy
    # token must not trigger the brand-new flag.
    chain = {"mint": "x", "exists": True, "mint_authority_renounced": True,
             "age_days_approx": 0.1, "age_complete": False}
    r = assess({"price_usd": 1.0, "market_cap_usd": 10_000_000}, chain)
    assert not any("Brand-new" in f["name"] for f in r["red_flags"]), r["red_flags"]
    chain["age_complete"] = True
    r2 = assess({"price_usd": 1.0, "market_cap_usd": 10_000_000}, chain)
    assert any("Brand-new" in f["name"] for f in r2["red_flags"])

def test_analyst_key_file_fallback():
    import tempfile
    from coingecko import CoinGecko
    saved = {k: os.environ.get(k) for k in ("COINGECKO_API_KEY", "COINGECKO_PRO", "COINGECKO_API_KEY_FILE")}
    try:
        os.environ.pop("COINGECKO_API_KEY", None)
        os.environ.pop("COINGECKO_PRO", None)
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("CG-testkey-not-real\n")
            path = f.name
        os.environ["COINGECKO_API_KEY_FILE"] = path
        cg = CoinGecko()
        assert cg.plan == "analyst" and cg.key_origin == "credentials-file"
        assert cg.base.startswith("https://pro-api.coingecko.com")
        assert cg._headers().get("x-cg-pro-api-key") == "CG-testkey-not-real"
        os.unlink(path)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

def test_movement_thin_book_warning():
    bullets = explain_movement({"change_24h_pct": 40, "change_1h_pct": 5, "change_7d_pct": 90,
                                "volume_24h_usd": 1000, "market_cap_usd": 1_000_000})
    assert any("thin book" in b for b in bullets)

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print(f"PASS {name}")
    print("All tests passed.")
