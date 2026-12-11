"""Tests for Jev blinding filter (PROTOCOL.md §2.5)."""

from pathlib import Path

import pytest

from probes.blinding_filter import (
    BlindingBreachError,
    assert_zero_sdd_leak,
    strip_sdd_from_deliverables,
    strip_sdd_from_diff,
)


def test_strip_sdd_from_diff_removes_sdd_and_capture():
    patch = (
        "diff --git a/.sdd/SPEC.md b/.sdd/SPEC.md\n"
        "new file mode 100644\n"
        "+# Secret spec\n"
        "diff --git a/src/app.py b/src/app.py\n"
        "index 111..222 100644\n"
        "+def hello(): return 1\n"
        "diff --git a/capture/session.jsonl b/capture/session.jsonl\n"
        "+{}\n"
    )
    cleaned = strip_sdd_from_diff(patch)
    assert ".sdd" not in cleaned
    assert "SPEC.md" not in cleaned
    assert "capture/session.jsonl" not in cleaned
    assert "diff --git a/src/app.py b/src/app.py" in cleaned
    assert_zero_sdd_leak(cleaned)


def test_strip_sdd_from_deliverables(tmp_path: Path):
    src = tmp_path / "deliv"
    (src / ".sdd").mkdir(parents=True)
    (src / ".sdd" / "PLAN.md").write_text("# Plan", encoding="utf-8")
    (src / "TASKS.md").write_text("- [x] task", encoding="utf-8")
    (src / "src").mkdir()
    (src / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")

    clean = strip_sdd_from_deliverables(src, tmp_path / "clean")
    assert not (clean / ".sdd").exists()
    assert not (clean / "TASKS.md").exists()
    assert (clean / "src" / "main.py").is_file()
    assert_zero_sdd_leak("clean state", clean)


def test_assert_zero_sdd_leak_raises_on_leak():
    with pytest.raises(BlindingBreachError):
        assert_zero_sdd_leak("diff --git a/.sdd/SPEC.md b/.sdd/SPEC.md\n")
    with pytest.raises(BlindingBreachError):
        assert_zero_sdd_leak("Here is PLAN.md content")
    with pytest.raises(BlindingBreachError):
        assert_zero_sdd_leak("Reading /capture/sdd-timeline.jsonl")
