"""Tests for `model align` as a canonical-source drift check."""
import json
from pathlib import Path

import pytest

from _cli_runner import invoke_cli as runner
from _catalog_db import provider, write_catalog_db
from model_switch._compat import toml_loads


@pytest.fixture
def yzr_paths(_isolate_yzr_state):
    return _isolate_yzr_state


BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
CHAT = "@opencode/ai/providers/alibaba/chat"
MESSAGES = "@opencode/ai/providers/alibaba/messages"


def _catalog(package=CHAT, base=BASE, models=None):
    if models is None:
        models = {"glm-5.3": None}
    return [provider("alibaba-cn", package, base, models)]


def _seed(yzr_paths, base=BASE, catalog=None):
    reg = """\
schema_version = 2

[[models]]
model_id = "glm-5.3"
provider = "yzr-dashscope"
canonical_provider = "alibaba-cn"
base_url = "{base}"
api_key = "SECRET"
""".format(base=base)
    Path(yzr_paths["models"]).write_text(reg)
    Path(yzr_paths["opencode"]).parent.mkdir(parents=True, exist_ok=True)
    Path(yzr_paths["opencode"]).write_text(json.dumps({
        "providers": {
            "yzr-dashscope": {
                "canonical": "alibaba-cn",
                "settings": {"baseURL": base, "apiKey": "SECRET"},
                "models": {"glm-5.3": {}},
            },
        },
    }))
    write_catalog_db(Path(yzr_paths["catalog"]),
                     _catalog() if catalog is None else catalog)


def test_align_reports_a_matching_source(yzr_paths):
    # Goal: Confirm an unchanged source stays valid
    # Case: Registry endpoint and catalog package both match
    # Checks: The row is ok and the run exits 0
    _seed(yzr_paths)
    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    assert "ok" in result.stdout
    assert "alibaba-cn" in result.stdout


def test_align_updates_a_drifted_base_url(yzr_paths):
    # Goal: Re-point the registry when the catalog moves the endpoint
    # Case: The registered base_url differs from the catalog one
    # Checks: The registry and rendered config take the catalog URL
    _seed(yzr_paths, base="https://old.example/v1")
    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    reg = toml_loads(Path(yzr_paths["models"]).read_text())
    assert reg["models"][0]["base_url"] == BASE
    cfg = json.loads(Path(yzr_paths["opencode"]).read_text())
    assert cfg["providers"]["yzr-dashscope"]["settings"]["baseURL"] == BASE


def test_align_updates_a_model_level_base_url(yzr_paths):
    # Goal: Honor per-model endpoint overrides during drift checks
    # Case: The catalog model declares its own settings.baseURL
    # Checks: Align writes that URL into the registry
    _seed(yzr_paths, catalog=_catalog(models={
        "glm-5.3": {"settings": {"baseURL": "https://alt.example"}}}))
    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    reg = toml_loads(Path(yzr_paths["models"]).read_text())
    assert reg["models"][0]["base_url"] == "https://alt.example"


def test_align_reports_missing_canonical_models(yzr_paths):
    # Goal: Surface models the catalog no longer serves
    # Case: The registry holds a model absent from the snapshot
    # Checks: The row is skipped with a model-missing reason and exit 1
    _seed(yzr_paths)
    path = Path(yzr_paths["models"])
    path.write_text(path.read_text() + """
[[models]]
model_id = "unknown-model"
provider = "yzr-dashscope"
canonical_provider = "alibaba-cn"
base_url = "{}"
api_key = "SECRET"
""".format(BASE))
    result = runner(["model", "align"])
    assert result.exit_code == 1
    line = [l for l in result.stdout.splitlines()
            if l.startswith("yzr-dashscope/unknown-model")][0]
    assert "skip" in line and "not in the catalog" in line


def test_align_checks_a_messages_package(yzr_paths):
    # Goal: Keep Messages aliases valid during catalog drift checks
    # Case: The canonical provider speaks Messages
    # Checks: Align succeeds without rewriting the registry or rendered config
    _seed(yzr_paths, catalog=_catalog(package=MESSAGES))
    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    assert "ok" in result.stdout


@pytest.mark.parametrize("package", [
    "@opencode/ai/providers/alibaba/responses",
    "@opencode/ai/providers/alibaba/images",
    "@opencode/ai/providers/openai-compatible",
    "aisdk:some-provider",
])
def test_align_rejects_an_unsupported_package(yzr_paths, package):
    # Goal: Preserve the protocol restriction for non-chat packages
    # Case: The provider package names another protocol or no protocol at all
    # Checks: The row is skipped with a package reason and the run exits 1
    _seed(yzr_paths, catalog=_catalog(package=package))
    result = runner(["model", "align"])
    assert result.exit_code == 1
    line = [l for l in result.stdout.splitlines()
            if l.startswith("yzr-dashscope/glm-5.3")][0]
    assert "skip" in line
    assert "not chat-completions or messages" in line


def test_align_reports_deprecated_models(yzr_paths):
    # Goal: Make upstream deprecations visible and actionable
    # Case: The catalog marks the canonical model as deprecated
    # Checks: The row reports it and the run exits 1
    _seed(yzr_paths, catalog=_catalog(models={
        "glm-5.3": {"status": "deprecated"}}))
    result = runner(["model", "align"])
    assert result.exit_code == 1, result.stdout
    assert "deprecated upstream" in result.stdout
    assert "1 deprecated" in result.stdout


def test_align_skips_a_group_with_mixed_endpoints(yzr_paths):
    # Goal: Keep the registry's one-endpoint-per-provider invariant
    # Case: Two models of one yzr-* group resolve to different catalog URLs
    # Checks: The whole group is skipped and nothing is written
    _seed(yzr_paths)
    path = Path(yzr_paths["models"])
    path.write_text(path.read_text() + """
[[models]]
model_id = "qwen3.8-flash"
provider = "yzr-dashscope"
canonical_provider = "alibaba-cn"
base_url = "{}"
api_key = "SECRET"
""".format(BASE))
    catalog_db = Path(yzr_paths["catalog"])
    catalog_db.unlink()
    write_catalog_db(catalog_db, _catalog(models={
        "glm-5.3": None,
        "qwen3.8-flash": {"settings": {"baseURL": "https://alt.example"}},
    }))
    result = runner(["model", "align"])
    assert result.exit_code == 1
    assert result.stdout.count("resolves to different base URLs") == 2
    reg = toml_loads(path.read_text())
    assert {m["base_url"] for m in reg["models"]} == {BASE}


def test_align_rerenders_the_config_without_drift(yzr_paths):
    # Goal: Keep opencode.json a pure render of models.toml
    # Case: The registry is clean but the config lists an extra model
    # Checks: Align exits 0, prunes the extra model and leaves the registry be
    _seed(yzr_paths)
    cfg_path = Path(yzr_paths["opencode"])
    cfg = json.loads(cfg_path.read_text())
    cfg["providers"]["yzr-dashscope"]["models"]["stale-model"] = {}
    cfg_path.write_text(json.dumps(cfg))
    before = Path(yzr_paths["models"]).read_text()

    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    models = json.loads(cfg_path.read_text())["providers"]["yzr-dashscope"][
        "models"]
    assert list(models) == ["glm-5.3"]
    assert Path(yzr_paths["models"]).read_text() == before


def test_align_checks_the_template_of_inherited_models(yzr_paths):
    # Goal: Keep inherits entries pointing at a backing template
    # Case: The template disappears, then the catalog serves the model itself
    # Checks: A missing template skips; a served model drops inherits
    _seed(yzr_paths)
    path = Path(yzr_paths["models"])
    path.write_text(path.read_text() + """
[[models]]
model_id = "qwen4-max"
provider = "yzr-dashscope"
canonical_provider = "alibaba-cn"
base_url = "{}"
api_key = "SECRET"
inherits = "glm-5.3"
display_name = "Qwen4 Max"
""".format(BASE))

    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    line = [l for l in result.stdout.splitlines()
            if l.startswith("yzr-dashscope/qwen4-max")][0]
    assert "ok" in line and "inherits glm-5.3" in line

    catalog_db = Path(yzr_paths["catalog"])
    catalog_db.unlink()
    write_catalog_db(catalog_db, _catalog(models={}))
    result = runner(["model", "align"])
    assert result.exit_code == 1
    line = [l for l in result.stdout.splitlines()
            if l.startswith("yzr-dashscope/qwen4-max")][0]
    assert "skip" in line
    assert "template 'glm-5.3' not in the catalog" in line

    served = _catalog(models={"glm-5.3": None, "qwen4-max": None})
    catalog_db.unlink()
    write_catalog_db(catalog_db, served)
    result = runner(["model", "align"])
    assert result.exit_code == 0, result.stdout
    assert "dropped inherits" in result.stdout
    entry = toml_loads(path.read_text())["models"][1]
    assert "inherits" not in entry and "display_name" not in entry
    providers = json.loads(Path(yzr_paths["opencode"]).read_text())["providers"]
    assert list(providers) == ["yzr-dashscope"]