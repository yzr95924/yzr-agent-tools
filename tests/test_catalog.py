"""Tests for catalog lookup of canonical chat providers."""
import json
import sqlite3

import pytest

from model_switch import catalog
from _catalog_db import CATALOG_KV_KEY, provider, write_catalog_db


CHAT = "@opencode/ai/providers/ours/chat"
MESSAGES = "@opencode/ai/providers/ours/messages"


def test_lookup_accepts_chat_and_messages_packages():
    # Goal: Keep both chat protocols addressable for aliasing
    # Case: The same model is served by a chat and a messages provider
    # Checks: Both become candidates and the messages base URL survives
    data = [
        provider("chat-src", CHAT, "https://ours.example/v1", {"m": None}),
        provider("messages-src", MESSAGES, "https://ours.example/anthropic",
                 {"m": None}),
    ]
    assert [c.provider for c in catalog.model_candidates(data, "m")] == [
        "chat-src", "messages-src"]
    found = catalog.lookup(data, "messages-src", "m")
    assert found.candidate.base_url == "https://ours.example/anthropic"


@pytest.mark.parametrize("package", [
    "@opencode/ai/providers/openai/responses",
    "@opencode/ai/providers/google/interactions",
    "@opencode/ai/providers/minimax/videos",
    "@opencode/ai/providers/openai-compatible",
    "@opencode/ai/providers/anthropic",
    "aisdk:some-provider",
])
def test_candidates_reject_every_other_package(package):
    # Goal: Alias only chat-completions and messages providers
    # Case: The provider package names another protocol or no protocol at all
    # Checks: No candidate is produced and the reason names the package
    data = [provider("other", package, "https://ours.example/v1", {"m": None})]
    assert catalog.model_candidates(data, "m") == []
    found = catalog.lookup(data, "other", "m")
    assert found.candidate is None
    assert "is not chat-completions or messages" in found.reason


def test_lookup_rejects_a_non_chat_model_type():
    # Goal: Keep image and other non-chat models out of the registry
    # Case: The provider speaks chat but the model is an image model
    # Checks: No candidate and a reason naming the type
    data = [provider("ours", CHAT, "https://ours.example/v1",
                     {"m": {"type": "image"}})]
    found = catalog.lookup(data, "ours", "m")
    assert found.candidate is None
    assert "type 'image' is not chat" in found.reason


def test_lookup_prefers_the_model_package_and_base_url():
    # Goal: Honor per-model overrides the way OpenCode does
    # Case: The provider speaks responses but this model re-pins chat
    # Checks: The model's package and baseURL win
    data = [provider("ours", "@opencode/ai/providers/openai/responses",
                     "https://ours.example/v1",
                     {"m": {"package": CHAT,
                            "settings": {"baseURL": "https://alt.example"}}})]
    found = catalog.lookup(data, "ours", "m")
    assert found.candidate.base_url == "https://alt.example"


def test_lookup_rejects_a_provider_without_a_base_url():
    # Goal: Never alias an endpoint-less provider
    # Case: Neither the model nor the provider declares a base URL
    # Checks: No candidate and a reason about the missing base URL
    data = [provider("ours", CHAT, "", {"m": None})]
    found = catalog.lookup(data, "ours", "m")
    assert found.candidate is None
    assert "no baseURL" in found.reason


def test_lookup_explains_a_missing_model():
    # Goal: Tell a missing model apart from an unusable package
    # Case: The provider exists but does not serve the model
    # Checks: No candidate and a model-missing reason
    data = [provider("ours", CHAT, "https://ours.example/v1",
                     {"other": None})]
    found = catalog.lookup(data, "ours", "m")
    assert found.candidate is None
    assert "not in the catalog" in found.reason


def test_lookup_explains_a_missing_provider():
    # Goal: Tell a missing provider apart from a missing model
    # Case: The canonical provider is absent from the snapshot
    # Checks: No candidate and a reason naming the provider
    found = catalog.lookup([], "ours", "m")
    assert found.candidate is None
    assert "provider 'ours' is not in the catalog" in found.reason


def test_lookup_tolerates_malformed_settings():
    # Goal: Never traceback on a partially malformed snapshot
    # Case: The model's settings is a list instead of a table
    # Checks: Lookup falls back to the provider base URL
    data = [provider("ours", CHAT, "https://ours.example/v1",
                     {"m": {"settings": ["nope"]}})]
    found = catalog.lookup(data, "ours", "m")
    assert found.candidate.base_url == "https://ours.example/v1"


def test_pick_requires_a_pin_when_candidates_are_ambiguous():
    # Goal: Refuse to guess between equally valid canonical providers
    # Case: Two chat providers serve the same model
    # Checks: Unpinned pick fails; pinning selects that provider
    data = [
        provider("a", CHAT, "https://a.example/v1", {"m": None}),
        provider("b", CHAT, "https://b.example/v1", {"m": None}),
    ]
    cands = catalog.model_candidates(data, "m")
    picked = catalog.pick(cands)
    assert picked.candidate is None
    assert "ambiguous" in picked.reason
    assert catalog.pick(cands, pin="b").candidate.provider == "b"


def test_load_cache_reads_opencode_snapshot(tmp_path):
    # Goal: Read the v9 snapshot the way OpenCode writes it
    # Case: An envelope with a base64+gzip provider array
    # Checks: Providers decode intact and the description carries a timestamp
    providers = [provider("ours", CHAT, "https://ours.example/v1",
                          {"m": None})]
    db = write_catalog_db(tmp_path / "opencode.db", providers)
    data, desc = catalog.load_cache(db)
    assert data == providers
    assert "updated" in desc


def test_load_cache_reports_missing_database(tmp_path):
    # Goal: Fail with a description instead of raising
    # Case: The snapshot database does not exist
    # Checks: No data and a missing-cache description
    data, desc = catalog.load_cache(tmp_path / "missing.db")
    assert data is None
    assert "no catalog cache" in desc


def test_fixture_writes_the_opencode_v9_catalog_key(tmp_path):
    # Goal: Keep the fixture on the key OpenCode 2.6.x writes
    # Case: Write an empty provider array
    # Checks: The kv table holds exactly the v9 key
    db = write_catalog_db(tmp_path / "opencode.db", [])
    con = sqlite3.connect(str(db))
    try:
        keys = [row[0] for row in con.execute("SELECT key FROM kv")]
    finally:
        con.close()
    assert keys == [CATALOG_KV_KEY]


def test_load_cache_ignores_the_v7_catalog_key(tmp_path):
    # Goal: Track the only key OpenCode 2.6.x writes, with no fallback
    # Case: The database holds the retired v7 key instead
    # Checks: The snapshot is reported as missing
    db = write_catalog_db(tmp_path / "opencode.db", [],
                          key="models-dev:v7:catalog")
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "no catalog cache" in desc


def test_load_cache_reports_a_corrupt_envelope(tmp_path):
    # Goal: Fail with a description instead of raising
    # Case: The envelope's base is not valid base64+gzip
    # Checks: No data and an unreadable-cache description
    db = tmp_path / "opencode.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO kv (key, value) VALUES (?, ?)",
                (CATALOG_KV_KEY, json.dumps({"base": "not base64"})))
    con.commit()
    con.close()
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "unreadable catalog cache" in desc


def test_load_cache_rejects_a_non_array_body(tmp_path):
    # Goal: Reject a snapshot that is not a provider array
    # Case: The decoded base is a JSON object
    # Checks: No data and an unexpected-shape description
    db = write_catalog_db(tmp_path / "opencode.db", {"not": "a list"})
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "unexpected catalog cache shape" in desc


def test_load_cache_rejects_a_non_object_provider(tmp_path):
    # Goal: Reject malformed providers at the load boundary
    # Case: The provider array holds a string
    # Checks: No data and an unexpected-shape description
    db = write_catalog_db(tmp_path / "opencode.db", ["oops"])
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "unexpected catalog cache shape" in desc


def test_load_cache_rejects_a_malformed_provider_info(tmp_path):
    # Goal: Reject malformed providers at the load boundary
    # Case: The provider info is a string instead of a table
    # Checks: No data and an unexpected-shape description
    db = write_catalog_db(tmp_path / "opencode.db",
                          [{"info": "x", "models": []}])
    data, desc = catalog.load_cache(db)
    assert data is None
    assert "unexpected catalog cache shape" in desc