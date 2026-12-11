"""Resolve canonical model sources from OpenCode's catalog cache.

The snapshot (kv key ``models-dev:v7:catalog``) is a base64+gzip JSON array of
providers. A provider carries its runtime ``package`` and the endpoint in
``info.settings.baseURL``; a model may override either with its own
``package`` / ``settings.baseURL``. OpenCode derives the protocol from the
package path's last segment (``/chat`` is Chat Completions, ``/messages`` is
Messages), so model-switch accepts only those two and rejects every other
package instead of aliasing a different protocol.
"""
import base64
import gzip
import json
import sqlite3
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from model_switch import paths


_CATALOG_KV_KEY = "models-dev:v7:catalog"

# OpenCode reads the protocol off the provider package's last path segment
_CHAT_PACKAGE_SUFFIXES = frozenset({"chat", "messages"})
_CHAT_TYPE = "chat"
_DEPRECATED_STATUS = "deprecated"

Catalog = List[Dict[str, Any]]


@dataclass
class Candidate:
    """One catalog provider serving a model over a chat package."""

    provider: str
    base_url: str
    deprecated: bool = False


@dataclass
class Lookup:
    """One provider/model resolution; ``reason`` explains an empty candidate."""

    candidate: Optional[Candidate]
    reason: str = ""


@dataclass
class Pick:
    """The outcome of narrowing candidates to one provider."""

    candidate: Optional[Candidate]
    reason: str
    alternatives: List[Candidate] = field(default_factory=list)


def _table(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _is_chat_package(package: Any) -> bool:
    """Whether the provider package speaks chat-completions or messages."""
    if not isinstance(package, str):
        return False
    return package.rsplit("/", 1)[-1] in _CHAT_PACKAGE_SUFFIXES


def _provider(data: Catalog, provider_id: str) -> Optional[Dict[str, Any]]:
    for provider in data:
        if not isinstance(provider, dict):
            continue
        if _table(provider.get("info")).get("id") == provider_id:
            return provider
    return None


def _model(provider: Dict[str, Any],
           model_id: str) -> Optional[Dict[str, Any]]:
    models = provider.get("models")
    for model in models if isinstance(models, list) else []:
        if isinstance(model, dict) and model.get("id") == model_id:
            return model
    return None


def _resolve_model(provider: Dict[str, Any],
                   model: Dict[str, Any]) -> Lookup:
    info = _table(provider.get("info"))
    model_type = model.get("type") or _CHAT_TYPE
    if str(model_type) != _CHAT_TYPE:
        return Lookup(None, "type {!r} is not chat".format(model_type))
    package = model.get("package") or info.get("package")
    if not _is_chat_package(package):
        return Lookup(None, "package {!r} is not chat-completions or "
                            "messages".format(package))
    base_url = (_table(model.get("settings")).get("baseURL")
                or _table(info.get("settings")).get("baseURL"))
    if not isinstance(base_url, str) or not base_url:
        return Lookup(None, "no baseURL on the model or the provider")
    return Lookup(Candidate(
        provider=info.get("id") or "",
        base_url=base_url,
        deprecated=model.get("status") == _DEPRECATED_STATUS,
    ))


def model_candidates(data: Catalog, model_id: str) -> List[Candidate]:
    """Every catalog provider serving ``model_id`` over a chat package."""
    out: List[Candidate] = []
    providers = [p for p in data if isinstance(p, dict)]
    for provider in sorted(providers,
                           key=lambda p: _table(p.get("info")).get("id") or ""):
        model = _model(provider, model_id)
        if model is None:
            continue
        found = _resolve_model(provider, model)
        if found.candidate is not None:
            out.append(found.candidate)
    return out


def lookup(data: Catalog, provider: str, model_id: str) -> Lookup:
    """Resolve one provider/model; ``reason`` names what blocks the alias."""
    entry = _provider(data, provider)
    if entry is None:
        return Lookup(None, "provider {!r} is not in the catalog".format(
            provider))
    model = _model(entry, model_id)
    if model is None:
        return Lookup(None, "not in the catalog")
    return _resolve_model(entry, model)


def pick(cands: List[Candidate], pin: Optional[str] = None) -> Pick:
    """Narrow candidates to one provider, or refuse with a reason.

    ``pin`` always wins and must exist. More than one candidate is always
    ambiguous: two built-in providers can serve the same model over the same
    endpoint while using different runtime packages.
    """
    if pin is not None:
        for c in cands:
            if c.provider == pin:
                return Pick(c, "pinned provider {!r}".format(pin))
        return Pick(None, "provider {!r} has no matching model".format(pin),
                    list(cands))
    if not cands:
        return Pick(None, "no catalog model with a chat-completions or "
                          "messages package")
    if len(cands) > 1:
        return Pick(None, "ambiguous catalog providers", list(cands))
    return Pick(cands[0], "single catalog provider")


def _is_provider(value: Any) -> bool:
    return (isinstance(value, dict)
            and isinstance(value.get("info"), dict)
            and isinstance(value.get("models"), list))


def load_cache(path: Optional[Path] = None) -> Tuple[Optional[Catalog], str]:
    """Read the catalog cache: ``(providers-or-None, human description)``.

    Never raises and never touches the network — every failure mode is local
    and reported in the description. The database is opened read-only.
    """
    p = Path(path) if path is not None else paths.catalog_db_file()
    if not p.exists():
        return None, "no catalog cache at {} (OpenCode builds it on first run)".format(p)
    try:
        con = sqlite3.connect(p.absolute().as_uri() + "?mode=ro", uri=True)
    except (OSError, ValueError, sqlite3.Error):
        return None, "unreadable catalog cache at {}".format(p)
    try:
        try:
            row = con.execute("SELECT value FROM kv WHERE key = ?",
                              (_CATALOG_KV_KEY,)).fetchone()
        except sqlite3.Error:
            return None, "unreadable catalog cache at {}".format(p)
    finally:
        con.close()
    if row is None:
        return None, "no catalog cache at {} (OpenCode builds it on first run)".format(p)
    try:
        envelope = json.loads(row[0])
        data = json.loads(gzip.decompress(base64.b64decode(envelope["base"])))
    except (ValueError, TypeError, KeyError, OSError, EOFError, zlib.error):
        return None, "unreadable catalog cache at {}".format(p)
    if not isinstance(data, list) or not all(
            _is_provider(provider) for provider in data):
        return None, "unexpected catalog cache shape at {}".format(p)
    updated = envelope.get("updatedAt")
    ts = (updated / 1000.0
          if isinstance(updated, (int, float)) and updated > 0
          else p.stat().st_mtime)
    stamp = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    return data, "{} (updated {})".format(p, stamp)