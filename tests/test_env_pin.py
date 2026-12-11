"""Tests for Gate 0 env-pin verification (PROTOCOL.md §1.2)."""

import json
import shutil
from pathlib import Path

import pytest

from experiment import REPO_ROOT, EnvPinError, main, verify_env_pin


def test_verify_env_pin_passes_on_repo():
    res = verify_env_pin(REPO_ROOT)
    assert res["status"] == "ok"
    assert res["core_sha"] == "514c384"
    assert res["models"]["codex_frontier"] == "gpt-6.2-astra"


def test_verify_env_pin_fails_on_lock_mismatch(tmp_path: Path):
    specs = tmp_path / "specs"
    specs.mkdir()
    shutil.copyfile(REPO_ROOT / "specs" / "env-pin.json", specs / "env-pin.json")
    shutil.copyfile(REPO_ROOT / "specs" / "study.yaml", specs / "study.yaml")
    (tmp_path / "uv.lock").write_text("tampered", encoding="utf-8")

    with pytest.raises(EnvPinError, match="uv.lock SHA-256 mismatch"):
        verify_env_pin(tmp_path)


def test_verify_env_pin_fails_on_core_sha_mismatch(tmp_path: Path):
    specs = tmp_path / "specs"
    specs.mkdir()
    pin = json.loads((REPO_ROOT / "specs" / "env-pin.json").read_text(encoding="utf-8"))
    pin["core_sha"] = "deadbeef"
    (specs / "env-pin.json").write_text(json.dumps(pin), encoding="utf-8")
    shutil.copyfile(REPO_ROOT / "specs" / "study.yaml", specs / "study.yaml")
    shutil.copyfile(REPO_ROOT / "uv.lock", tmp_path / "uv.lock")

    with pytest.raises(EnvPinError, match="commit mismatch"):
        verify_env_pin(tmp_path)


def test_cli_exits_2_on_env_pin_error(monkeypatch):
    monkeypatch.setattr("experiment.verify_env_pin", lambda _root: (_ for _ in ()).throw(EnvPinError("bad")))
    rc = main(["check-env"])
    assert rc == 2
