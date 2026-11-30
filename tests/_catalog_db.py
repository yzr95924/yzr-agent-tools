"""Fixture writer for OpenCode's catalog cache (its SQLite database).

Mirrors the real shape OpenCode 2.4.3 writes: table ``kv``, row
``models-dev:v4:catalog`` whose value is a JSON envelope carrying the
provider map as a JSON string in ``body``. Providers carry no ``api`` of their
own — every model entry holds its own ``api`` route dict,
``capabilities.reasoning`` block and MIME-typed ``modalities``.
"""
import json
import sqlite3

CATALOG_KV_KEY = "models-dev:v4:catalog"


def write_catalog_db(path, providers, updated_ms=1790181352116,
                     key=CATALOG_KV_KEY):
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = json.dumps({"updatedAt": updated_ms, "digest": "fixture",
                           "body": json.dumps(providers)})
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO kv (key, value) VALUES (?, ?)", (key, envelope))
    con.commit()
    con.close()
    return path
