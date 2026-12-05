"""Tests for catalog lookup of canonical chat providers."""
import sqlite3

from model_switch import catalog
from _catalog_db import write_catalog_db


def _route(base_url, package):
    return {"base_url": base_url, "sdk": {"opencodeai": package}}


def _entry(api):
    return {"type": "chat", "api": api}


def test_default_route_uses_the_first_packaged_api():
    entry = _entry({
        "messages": {"base_url": "https://ours.example/anthropic"},
        "chat-completions": _route(
            "https://ours.example/v1", "@opencode/ai/p/chat"),
    })
    assert catalog.default_route(entry) == (
        "chat-completions", "https://ours.example/v1")


def test_model_candidates_accept_chat_and_messages_default_routes():
    # Goal: Alias both chat protocols without accepting other API routes.
    # Case: The same model is served over chat-completions, messages and responses.
    # Checks: Only chat-completions and messages providers become candidates.
    data = {
        "ours": {"models": {"m": _entry({
            "chat-completions": _route("https://ours.example/v1", "@p/a"),
        })}},
        "messages-only": {"models": {"m": _entry({
            "messages": _route("https://ours.example/anthropic", "@p/m"),
        })}},
        "responses-only": {"models": {"m": _entry({
            "responses": _route("https://ours.example/v1", "@p/r"),
        })}},
    }
    assert [c.provider for c in catalog.model_candidates(data, "m")] == [
        "messages-only", "ours"]


def test_lookup_accepts_a_messages_default_route():
    # Goal: Resolve a Messages model through its canonical provider.
    # Case: MiniMax serves MiniMax-M4 over messages.
    # Checks: The candidate keeps the provider and Anthropic-compatible base URL.
    data = {
        "minimax-cn-coding-plan": {"models": {"MiniMax-M4": _entry({
            "messages": _route(
                "https://api.minimax.cn/anthropic/v1", "@p/minimax"),
        })}},
    }
    candidate = catalog.lookup(data, "minimax-cn-coding-plan", "MiniMax-M4")
    assert candidate.provider == "minimax-cn-coding-plan"
    assert candidate.base_url == "https://api.minimax.cn/anthropic/v1"


def test_pick_requires_a_pin_when_candidates_are_ambiguous():
    data = {
        "a": {"models": {"m": _entry({
            "chat-completions": _route("https://a.example/v1", "@p/a"),
        })}},
        "b": {"models": {"m": _entry({
            "chat-completions": _route("https://b.example/v1", "@p/b"),
        })}},
    }
    cands = catalog.model_candidates(data, "m")
    picked = catalog.pick(cands)
    assert picked.candidate is None
    assert "ambiguous" in picked.reason
    assert catalog.pick(cands, pin="b").candidate.provider == "b"


def test_lookup_resolves_a_canonical_provider_and_model():
    data = {
        "zai-coding-plan": {"models": {"glm-5.3": _entry({
            "chat-completions": _route(
                "https://api.z.ai/api/coding/paas/v4", "@p/zai"),
        })}},
    }
    candidate = catalog.lookup(data, "zai-coding-plan", "glm-5.3")
    assert candidate.provider == "zai-coding-plan"
    assert candidate.base_url == "https://api.z.ai/api/coding/paas/v4"
    assert catalog.lookup(data, "zai-coding-plan", "missing") is None


def test_load_cache_reads_opencode_snapshot(tmp_path):
    providers = {
        "ours": {"models": {"m": _entry({
            "chat-completions": _route("https://ours.example/v1", "@p/a"),
        })}},
    }
    db = write_catalog_db(tmp_path / "opencode.db", providers)
    data, desc = catalog.load_cache(db)
    assert data == providers
    assert "updated" in desc


def test_load_cache_reports_missing_database(tmp_path):
    data, desc = catalog.load_cache(tmp_path / "missing.db")
    assert data is None
    assert "no catalog cache" in desc


def test_fixture_writes_the_opencode_v4_catalog_key(tmp_path):
    db = write_catalog_db(tmp_path / "opencode.db", {})
    con = sqlite3.connect(str(db))
    try:
        keys = [row[0] for row in con.execute("SELECT key FROM kv")]
    finally:
        con.close()
    assert keys == ["models-dev:v4:catalog"]


def test_load_cache_ignores_the_v3_catalog_key(tmp_path):
    db = write_catalog_db(tmp_path / "opencode.db", {},
                          key="models-dev:v3:catalog")
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "no catalog cache" in desc
