"""Worker URL resolution (Wave 1-C): the ONE shared resolver.

The Worker address used to be read from the ``MIMFORGE_WORKER_URL``
environment variable only, in several places -- so a shipped
(frozen) build, which has no developer environment, could never
reach the Worker. It now resolves like the Firebase config:
env var first (developer override, always wins), then the
``worker_config.json`` staged into the bundle at packaging time
by ``setup/fetch_bundled_assets.py::stage_worker_config``, else
``""`` (NOT SET UP). These tests pin that order, the honest
empty result, malformed-file tolerance, and the staging step.
No network is touched.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from mimforge import resources
from mimforge.resources import load_worker_url

ROOT = Path(__file__).resolve().parents[1]
FETCH_PATH = ROOT / "setup" / "fetch_bundled_assets.py"

STAGED_URL = "https://staged-worker.example.invalid/"
ENV_URL = "https://env-worker.example.invalid/"


def _load_fetch_module():
    spec = importlib.util.spec_from_file_location(
        "fetch_bundled_assets_worker", FETCH_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def isolated_roots(tmp_path, monkeypatch):
    """Point the bundled root and the per-user home at empty
    temp dirs, with the env var unset: the NOT SET UP baseline."""
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MIMFORGE_BUNDLED_DIR", str(bundled))
    monkeypatch.setenv("MIMFORGE_HOME", str(home))
    monkeypatch.delenv("MIMFORGE_WORKER_URL", raising=False)
    return bundled, home


def _stage_worker_file(bundled: Path, payload) -> Path:
    config_dir = bundled / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "worker_config.json"
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_empty_when_neither_env_nor_bundled(isolated_roots):
    assert load_worker_url() == ""


def test_bundled_used_when_env_unset(isolated_roots):
    bundled, _home = isolated_roots
    _stage_worker_file(bundled, {"worker_url": STAGED_URL})
    assert load_worker_url() == STAGED_URL


def test_env_wins_over_bundled(isolated_roots, monkeypatch):
    bundled, _home = isolated_roots
    _stage_worker_file(bundled, {"worker_url": STAGED_URL})
    monkeypatch.setenv("MIMFORGE_WORKER_URL", ENV_URL)
    assert load_worker_url() == ENV_URL


def test_empty_env_disables_even_with_staged_config(
    isolated_roots, monkeypatch
):
    """Set-but-empty is the explicit disable (2026-12-08): CI
    stages a real worker_config.json before the test gate, and
    the suite's NOT SET UP baseline must hold anyway."""
    bundled, _home = isolated_roots
    _stage_worker_file(bundled, {"worker_url": STAGED_URL})
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "")
    assert load_worker_url() == ""


def test_malformed_staged_json_treated_as_absent(isolated_roots):
    bundled, _home = isolated_roots
    _stage_worker_file(bundled, "{not json at all")
    assert load_worker_url() == ""


def test_staged_json_wrong_shape_treated_as_absent(isolated_roots):
    bundled, _home = isolated_roots
    _stage_worker_file(bundled, {"worker_url": 42})
    assert load_worker_url() == ""
    _stage_worker_file(bundled, ["not", "a", "dict"])
    assert load_worker_url() == ""
    _stage_worker_file(bundled, {"worker_url": "   "})
    assert load_worker_url() == ""


def test_worker_config_path_and_report(isolated_roots):
    bundled, _home = isolated_roots
    assert resources.worker_config_path() is None
    staged = _stage_worker_file(bundled, {"worker_url": STAGED_URL})
    assert resources.worker_config_path() == staged
    report = resources.describe_resolution()
    assert report["worker_config"]["path"] == str(staged)
    assert report["worker_config"]["source"] == "bundled"


def test_existing_readers_delegate_to_the_resolver(isolated_roots, monkeypatch):
    """The pre-existing public names keep working and now see
    the bundled config, not just the env var."""
    from mimforge.assisted_analysis import (
        worker_url_from_env as assisted_url,
    )
    from mimforge.muse_stations import (
        worker_url_from_env as stations_url,
    )

    bundled, _home = isolated_roots
    _stage_worker_file(bundled, {"worker_url": STAGED_URL})
    assert assisted_url() == STAGED_URL
    assert stations_url() == STAGED_URL
    monkeypatch.setenv("MIMFORGE_WORKER_URL", ENV_URL)
    assert assisted_url() == ENV_URL
    assert stations_url() == ENV_URL


# ------------------------------------------------------------ staging


@pytest.fixture()
def fetch_stage(tmp_path, monkeypatch):
    """The fetch module with BUNDLED + REPO_ROOT redirected to a
    temp tree (no .env.local there unless a test writes one)."""
    module = _load_fetch_module()
    bundled = tmp_path / "bundled"
    monkeypatch.setattr(module, "BUNDLED", bundled)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.delenv("MIMFORGE_WORKER_URL", raising=False)
    return module, bundled, tmp_path


def test_stage_worker_config_writes_file_when_env_set(
    fetch_stage, monkeypatch, capsys
):
    module, bundled, _root = fetch_stage
    monkeypatch.setenv("MIMFORGE_WORKER_URL", ENV_URL)
    module.stage_worker_config()
    dest = bundled / "config" / "worker_config.json"
    assert json.loads(dest.read_text(encoding="utf-8")) == {
        "worker_url": ENV_URL
    }
    # The value itself is never printed (mirrors Firebase staging).
    assert ENV_URL not in capsys.readouterr().out


def test_stage_worker_config_skips_with_warning_when_unset(
    fetch_stage, capsys
):
    module, bundled, _root = fetch_stage
    module.stage_worker_config()
    assert not (bundled / "config" / "worker_config.json").exists()
    assert "WARNING" in capsys.readouterr().out


def test_stage_worker_config_refuses_malformed_url(
    fetch_stage, monkeypatch, capsys
):
    module, bundled, _root = fetch_stage
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "http://not-https.example/")
    module.stage_worker_config()
    assert not (bundled / "config" / "worker_config.json").exists()
    assert "WARNING" in capsys.readouterr().out


def test_stage_worker_config_reads_env_local(fetch_stage, capsys):
    module, bundled, root = fetch_stage
    (root / ".env.local").write_text(
        f"MIMFORGE_WORKER_URL={STAGED_URL}\n", encoding="utf-8"
    )
    module.stage_worker_config()
    dest = bundled / "config" / "worker_config.json"
    assert json.loads(dest.read_text(encoding="utf-8")) == {
        "worker_url": STAGED_URL
    }
    assert STAGED_URL not in capsys.readouterr().out
