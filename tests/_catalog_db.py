"""Fixture writer for OpenCode's catalog cache (its SQLite database).

Mirrors the real shape OpenCode 2.5.x writes: table ``kv``, row
``models-dev:v7:catalog`` whose value is a JSON envelope carrying the
base64+gzip-encoded provider array in ``base``. A provider is
``{info: {id, name, package, settings: {baseURL}}, models: [...]}``; a model
may override the provider's ``package`` or ``settings.baseURL``.
"""
import base64
import gzip
import json
import sqlite3

CATALOG_KV_KEY = "models-dev:v7:catalog"


def provider(provider_id, package, base_url, models):
    """One provider object; ``models`` maps model IDs to override dicts."""
    entries = []
    for model_id, overrides in models.items():
        entry = {"id": model_id, "modelID": model_id,
                 "providerID": provider_id, "type": "chat"}
        entry.update(overrides or {})
        entries.append(entry)
    return {
        "info": {
            "id": provider_id,
            "name": provider_id,
            "activation": "auto",
            "package": package,
            "settings": {"baseURL": base_url} if base_url else {},
        },
        "models": entries,
    }


def write_catalog_db(path, providers, updated_ms=1790181352116,
                     key=CATALOG_KV_KEY):
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = json.dumps({
        "updatedAt": updated_ms,
        "digest": "fixture",
        "version": "2.5.1",
        "base": base64.b64encode(
            gzip.compress(json.dumps(providers).encode("utf-8"))).decode("ascii"),
    })
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO kv (key, value) VALUES (?, ?)", (key, envelope))
    con.commit()
    con.close()
    return path
