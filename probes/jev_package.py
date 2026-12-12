"""Jev paketi kurucusu — çöp dışlama ve kesmesiz tam dosya paketi.

evalcore `_format_blind_state` paketi 76k karakter, patch'i 36k, dosya başına 8k ile sınırlar ve
dosyanın ortasını keser; bu da mimari kablolama kanıtını hakemden saklıyordu. Bu modül, hem altın
çözüm hem gerçek koşu yolu için tek paket kurucusunu sağlar.
"""

from __future__ import annotations

import difflib
from pathlib import Path

JEV_PACKAGE_MAX_CHARS = 34_000

# Pakete girmeyecek dizinler: önbellek, sanal ortam, VCS ve körlük açısından yasak yollar.
JEV_PACKAGE_SKIP_DIRS = frozenset(
    {
        ".git",
        ".sdd",
        "capture",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "node_modules",
        ".tox",
        "htmlcov",
        ".coverage",
    }
)
JEV_PACKAGE_SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".so", ".dylib", ".bin"})
# Körlük: bu dosya adları hakem paketine giremez (PROTOCOL §2.5).
JEV_PACKAGE_SKIP_NAMES = frozenset({"SPEC.md", "PLAN.md", "TASKS.md", ".DS_Store"})


def _jev_excluded(rel: Path) -> bool:
    """Jev paketine girmeyecek dosya mı (önbellek/çöp/körlük yolu)?"""
    if any(part in JEV_PACKAGE_SKIP_DIRS for part in rel.parts):
        return True
    if rel.name in JEV_PACKAGE_SKIP_NAMES:
        return True
    return rel.suffix.lower() in JEV_PACKAGE_SKIP_SUFFIXES


def _line_counts(old: str, new: str) -> tuple[int, int]:
    adds = dels = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), n=0, lineterm=""):
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            adds += 1
        elif line.startswith("-"):
            dels += 1
    return adds, dels


def build_jev_package(starter: Path, workspace: Path) -> str:
    """Değişiklik özeti + tam dosya içerikleri (çöp/körlük yolu hariç, kesme yok)."""
    entries: list[tuple[Path, str, int, int]] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(workspace)
        if _jev_excluded(rel):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        old_path = starter / rel
        old = old_path.read_text(encoding="utf-8") if old_path.is_file() else ""
        adds, dels = _line_counts(old, text)
        entries.append((rel, text, adds, dels))

    # Testler en sona: kaynak modüller rubric kalemlerine daha yakın.
    entries.sort(key=lambda item: (item[0].parts[0] == "tests", str(item[0])))

    summary = ["=== CHANGE SUMMARY ==="]
    summary.extend(f"{rel}: +{adds}/-{dels}" for rel, _, adds, dels in entries)
    parts = summary
    used = len("\n".join(parts))
    omitted: list[str] = []
    for rel, text, _, _ in entries:
        block = f"\n=== FILE: {rel} ===\n{text}"
        if used + len(block) > JEV_PACKAGE_MAX_CHARS:
            omitted.append(str(rel))
            continue
        parts.append(block)
        used += len(block)
    if omitted:
        parts.append("\n=== NOT INCLUDED (package budget) ===")
        parts.extend(omitted)
    return "\n".join(parts)
