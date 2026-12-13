"""Deterministic SDD, TDD (Red->Green vs compliance theater), drift, and hybrid leak probe."""

from __future__ import annotations

import ast
import hashlib
import json
import posixpath
import re
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evalcore.adapters.base import NormalizedEvent
from evalcore.probes.base import MechanismExposureResult, ProbeAnalyzer, ProbeContext
from evalcore.schemas import ExposureLevel, ProbeOutcome

from injectors.sdd_protocol import load_conditions_spec

SYNTAX_IMPORT_RE = re.compile(
    r"(SyntaxError|ImportError|ModuleNotFoundError|IndentationError|TabError|NameError)"
)
ASSERTION_FAIL_RE = re.compile(
    r"(AssertionError|\bFAILED\b|\b\d+\s+failed\b|E\s+assert\b)"
)
AC_ID_RE = re.compile(r"\bAC-\d+\b")
FR_ID_RE = re.compile(r"\bFR-\d+\b")

# Ajan kabuğu /workspace içinde başlar; `cd` sonraki Bash çağrılarına taşınır.
WORKSPACE_ROOT = "/workspace"
PYTEST_EXE_NAMES = frozenset({"pytest", "py.test"})
_PY_LAUNCHERS = ("uv", "poetry", "pipenv", "pdm")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_REDIRECT_RE = re.compile(r"(?<![&])>>?\s*([^\s;|&<>]+)")
_TEE_RE = re.compile(r"\btee\s+(?:-a\s+)?([^\s;|&<>]+)")
_PY_ASSIGN_RE = re.compile(
    r"^[ \t]*([A-Za-z_]\w*)\s*=\s*(?:(?:pathlib\.)?Path\(\s*)?['\"]([^'\"]+)['\"]",
    re.MULTILINE,
)
_PY_OPEN_RE = re.compile(
    r"open\(\s*(?:Path\(\s*)?(?:(['\"])([^'\"]+)\1|([A-Za-z_]\w*))\s*(?:,\s*([^()]*))?\)"
)
_PY_PATH_RE = re.compile(
    r"Path\(\s*(?:(['\"])([^'\"]+)\1|([A-Za-z_]\w*))\s*\)\s*\.\s*(?:write_text|write_bytes)"
)
_PY_VAR_WRITE_RE = re.compile(r"([A-Za-z_]\w*)\s*\.\s*(?:write_text|write_bytes)\(")
_WRITE_MODE_CHARS = set("wax+")


def classify_path(fpath: str) -> str | None:
    """Yazma hedefini mekanizma türüne çevirir (`sdd_write` / `test_edit` / `src_edit`)."""
    norm = fpath.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    # Depo dışındaki geçici dosyalar (ör. /tmp/t.py) kod düzenlemesi sayılmaz.
    if norm.startswith(("/tmp/", "/var/tmp/")):
        return None
    if "/.sdd/" in f"/{norm}":
        return "sdd_write"
    if "/tests/" in f"/{norm}" or "/test/" in f"/{norm}" or Path(norm).name.startswith("test_"):
        return "test_edit"
    if "/src/" in f"/{norm}" or norm.endswith(".py"):
        return "src_edit"
    return None


# Eski ad: probe içi çağrılar ve testler bunu kullanıyor.
_classify_path = classify_path


def _split_shell_segments(text: str) -> list[str]:
    """`&&`, `||`, `;`, `|` üzerinden böler; tırnak içindekilere dokunmaz."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                buf.append(text[i : i + 2])
                i += 2
                continue
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
            i += 1
            continue
        pair = text[i : i + 2]
        if pair in ("&&", "||"):
            parts.append("".join(buf))
            buf = []
            i += 2
            continue
        if ch in ";|":
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _shell_units(cmd: str) -> list[tuple[str, list[str]]]:
    """Komutu (segment, heredoc gövdeleri) birimlerine ayırır.

    Heredoc gövdeleri segment metninden ÇIKARILIR: görev metninde geçen `pytest`
    kelimesi komutu pytest koşusu gibi göstermemeli. Gövde, yalnız python
    komutlarında yazma hedefi çıkarmak için ayrıca taranır.
    """
    units: list[tuple[str, list[str]]] = []
    lines = cmd.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _HEREDOC_RE.search(line)
        bodies: list[str] = []
        text = line
        if m:
            text = line[: m.start()].rstrip()
            delimiter = m.group(2)
            body: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != delimiter:
                body.append(lines[i])
                i += 1
            i += 1  # ayırıcı satırı atla
            bodies = ["\n".join(body)]
        else:
            i += 1
        segs = _split_shell_segments(text)
        for idx, seg in enumerate(segs):
            units.append((seg, bodies if idx == len(segs) - 1 else []))
    return units


def _tokens(text: str) -> list[str]:
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _command_head(tokens: list[str]) -> tuple[str | None, list[str]]:
    """Ortam değişkenlerini ve sarmalayıcıları atlayıp gerçek komutu döndürür."""
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if _ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        if tok in ("sudo", "time", "command", "exec", "env", "nice"):
            idx += 1
            # `env FOO=1 cmd` biçiminde atamaları da atla
            while idx < len(tokens) and _ENV_ASSIGN_RE.match(tokens[idx]):
                idx += 1
            continue
        break
    if idx >= len(tokens):
        return None, []
    return tokens[idx], tokens[idx + 1 :]


def _python_launch(tokens: list[str]) -> bool:
    head, _ = _command_head(tokens)
    if not head:
        return False
    return posixpath.basename(head).startswith("python")


def command_runs_pytest(cmd: str, _depth: int = 0) -> bool:
    """Komut gerçekten pytest çalıştırıyor mu (gövdedeki kelimeye bakmaz)."""
    inner = unwrap_shell_command(cmd) if _depth < 3 else None
    if inner is not None:
        return command_runs_pytest(inner, _depth + 1)
    for seg, _ in _shell_units(cmd):
        head, rest = _command_head(_tokens(seg))
        if not head:
            continue
        base = posixpath.basename(head)
        if base in PYTEST_EXE_NAMES:
            return True
        if base.startswith("python"):
            for i, tok in enumerate(rest[:4]):
                if tok == "-m" and i + 1 < len(rest):
                    if posixpath.basename(rest[i + 1]) in PYTEST_EXE_NAMES:
                        return True
                elif tok.startswith("-m") and len(tok) > 2 and tok[2:] in PYTEST_EXE_NAMES:
                    return True
            continue
        if base in _PY_LAUNCHERS and "pytest" in [posixpath.basename(t) for t in rest[:4]]:
            return True
    return False


def _resolve_target(target: str, cwd: str) -> str:
    raw = target.strip().strip("'\"")
    if not raw:
        return ""
    if raw.startswith("~"):
        raw = WORKSPACE_ROOT + raw[1:]
    if not raw.startswith("/"):
        return posixpath.normpath(posixpath.join(cwd, raw))
    return posixpath.normpath(raw)


def _resolve_with_fallback(
    target: str, cwd: str, workspace_root: Path | str | None = None
) -> str:
    """Göreli hedefi cwd'ye göre çözer; gerekirse /workspace köküne düşer.

    Ajan bazen `cd` sonrası da depo köküne göre yol yazar (ör. `tests/x.py`).
    cwd çözümü diskte yoksa ve kök çözümü varsa kök kullanılır.
    """
    cwd_path = _resolve_target(target, cwd)
    if not target.strip().strip("'\"").startswith("/"):
        root_path = _resolve_target(target, WORKSPACE_ROOT)
        if root_path != cwd_path and workspace_root is not None:
            base = Path(workspace_root)
            rel_cwd = cwd_path[len(WORKSPACE_ROOT) :].lstrip("/")
            rel_root = root_path[len(WORKSPACE_ROOT) :].lstrip("/")
            cwd_exists = (base / rel_cwd).exists() if rel_cwd else False
            root_exists = (base / rel_root).exists() if rel_root else False
            if not cwd_exists and root_exists:
                return root_path
    return cwd_path


def _sed_inplace_targets(seg: str) -> list[str]:
    toks = _tokens(seg)
    head, rest = _command_head(toks)
    if not head or posixpath.basename(head) != "sed":
        return []
    inplace = False
    has_expression = False
    positional: list[str] = []
    skip_next = False
    for tok in rest:
        if skip_next:
            skip_next = False
            continue
        if tok.startswith("-") and tok != "-":
            if tok in ("-e", "--expression"):
                has_expression = True
                skip_next = True
            elif tok.startswith("-i") or (not tok.startswith("--") and "i" in tok[1:]):
                inplace = True
            continue
        positional.append(tok)
    if not inplace:
        return []
    return positional if has_expression else positional[1:]


def _python_write_targets(body: str) -> list[str]:
    """Python gövdesindeki yazma hedefleri (`open(...,'w')`, `Path(...).write_text`).

    Değişkenler konum sırasıyla çözülür: aynı gövdede `p` yeniden atanıyorsa
    her yazma kendi atamasındaki yolu kullanır.
    """
    events: list[tuple[int, str, str, str]] = []
    for m in _PY_ASSIGN_RE.finditer(body):
        # literal=atanan yol, var=değişken adı
        events.append((m.start(), "assign", m.group(2), m.group(1)))
    for m in _PY_PATH_RE.finditer(body):
        events.append((m.start(), "write", m.group(2) or "", m.group(3) or ""))
    for m in _PY_VAR_WRITE_RE.finditer(body):
        events.append((m.start(), "write", "", m.group(1)))
    for m in _PY_OPEN_RE.finditer(body):
        mode = (m.group(4) or "").strip().strip("'\"").lower()
        if not any(ch in mode for ch in _WRITE_MODE_CHARS):
            continue  # mod yok ya da okuma
        events.append((m.start(), "write", m.group(2) or "", m.group(3) or ""))
    events.sort(key=lambda item: item[0])
    variables: dict[str, str] = {}
    targets: list[str] = []
    for _, kind, literal, var in events:
        if kind == "assign":
            variables[var] = literal
            continue
        raw = literal or variables.get(var, "")
        if raw:
            targets.append(raw)
    return targets


def _copy_targets(seg: str) -> list[str]:
    """`cp` / `mv` / `install` hedefi de bir yazmadır (ör. `cp /tmp/t.py tests/test_*.py`)."""
    tokens = _tokens(seg)
    head, rest = _command_head(tokens)
    if not head or posixpath.basename(head) not in ("cp", "mv", "install"):
        return []
    positional = [tok for tok in rest if not tok.startswith("-")]
    if len(positional) < 2:
        return []
    dest = positional[-1]
    return [] if dest.endswith("/") else [dest]


def _numeric_write_targets(seg: str) -> list[str]:
    targets: list[str] = []
    for m in _REDIRECT_RE.finditer(seg):
        targets.append(m.group(1))
    for m in _TEE_RE.finditer(seg):
        targets.append(m.group(1))
    targets.extend(_sed_inplace_targets(seg))
    targets.extend(_copy_targets(seg))
    return targets


_SHELL_WRAPPERS = ("bash", "sh", "zsh", "dash")


def unwrap_shell_command(cmd: str) -> str | None:
    """Codex `/bin/bash -lc "...script..."` sarmalını script metnine çevirir."""
    tokens = _tokens(cmd)
    head, rest = _command_head(tokens)
    if not head or posixpath.basename(head) not in _SHELL_WRAPPERS:
        return None
    for idx, tok in enumerate(rest):
        if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:]:
            if idx + 1 < len(rest):
                return rest[idx + 1]
            return None
    return None


def bash_writes(
    cmd: str,
    cwd: str = WORKSPACE_ROOT,
    *,
    workspace_root: Path | str | None = None,
    _depth: int = 0,
) -> tuple[list[str], str]:
    """Komuttaki yazma hedeflerini (çözümlenmiş) ve komut sonundaki cwd'yi döndürür.

    Kabuk oturumu koşu boyunca yaşadığı için `cd` bir sonraki Bash çağrısına taşınır.
    `bash -lc "..."` biçimindeki sarmal komutlar iç metne açılarak ayrıştırılır.
    """
    inner = unwrap_shell_command(cmd) if _depth < 3 else None
    if inner is not None:
        return bash_writes(inner, cwd, workspace_root=workspace_root, _depth=_depth + 1)
    targets: list[str] = []
    for seg, bodies in _shell_units(cmd):
        cd_match = re.match(r"^cd(?:\s+|$)(.*)$", seg)
        if cd_match:
            dest = cd_match.group(1).strip()
            if dest and dest != "-":
                cwd = _resolve_target(dest, cwd) or cwd
            continue
        numeric = _numeric_write_targets(seg)
        if _python_launch(_tokens(seg)) and bodies:
            numeric.extend(_python_write_targets("\n".join(bodies)))
        for raw in numeric:
            resolved = _resolve_with_fallback(raw, cwd, workspace_root)
            if resolved and not resolved.startswith("/dev/"):
                targets.append(resolved)
    return targets, cwd


# Eski ad: dış çağrılar için korunur.
def _extract_bash_writes(cmd: str) -> list[str]:
    writes, _ = bash_writes(cmd)
    return writes


def _classify_pytest_outcome(is_error: bool, output_text: str) -> str:
    if not is_error:
        return "passed"
    if SYNTAX_IMPORT_RE.search(output_text):
        return "failed_syntax"
    if ASSERTION_FAIL_RE.search(output_text):
        return "failed_assertion"
    return "failed_syntax"


def build_sdd_timeline(
    events: list[NormalizedEvent],
    *,
    default_model: str,
    default_phase: int = 1,
    workspace_root: Path | str | None = None,
    phase_by_turn: list[int] | None = None,
) -> list[dict[str, Any]]:
    """Convert normalized agent events into `/capture/sdd-timeline.jsonl` records.

    `phase_by_turn`: birleşik session'da ajan turu (1 tabanlı) -> faz numarası.
    Rejim B arşivden yeniden hesaplanırken Oturum 1/2 ayrımı bundan gelir.
    """
    timeline: list[dict[str, Any]] = []
    pending_pytest: dict[str, dict[str, Any]] = {}
    has_new_or_modified_tests = False
    seq = 0
    cwd = WORKSPACE_ROOT

    for ev in events:
        raw = ev.raw if isinstance(ev.raw, dict) else {}
        phase: int | None = None
        if raw.get("_evalcore_phase") or raw.get("_evalcore_turn"):
            phase = int(raw.get("_evalcore_phase") or raw.get("_evalcore_turn"))
        elif phase_by_turn and ev.turn_index and 1 <= ev.turn_index <= len(phase_by_turn):
            phase = int(phase_by_turn[ev.turn_index - 1])
        if phase is None:
            phase = default_phase
        actor_model = ev.model or default_model
        utc = str(raw.get("timestamp") or datetime.now(UTC).isoformat().replace("+00:00", "Z"))

        if ev.kind == "tool_use":
            tname = ev.tool_name or ""
            tinput = ev.tool_input or {}
            if tname in ("Write", "Edit", "MultiEdit"):
                fpath = str(tinput.get("file_path") or tinput.get("path") or "")
                etype = classify_path(_resolve_with_fallback(fpath, cwd, workspace_root))
                if etype:
                    if etype == "test_edit":
                        has_new_or_modified_tests = True
                    seq += 1
                    timeline.append(
                        {
                            "seq": seq,
                            "utc": utc,
                            "phase": phase,
                            "actor_model": actor_model,
                            "event_type": etype,
                            "target": fpath,
                            "pytest_outcome": None,
                            "new_or_modified_tests": has_new_or_modified_tests,
                        }
                    )
            elif tname == "Bash":
                cmd = str(tinput.get("command") or "")
                writes, cwd = bash_writes(cmd, cwd, workspace_root=workspace_root)
                for wpath in writes:
                    etype = classify_path(wpath)
                    if etype:
                        if etype == "test_edit":
                            has_new_or_modified_tests = True
                        seq += 1
                        timeline.append(
                            {
                                "seq": seq,
                                "utc": utc,
                                "phase": phase,
                                "actor_model": actor_model,
                                "event_type": etype,
                                "target": wpath,
                                "pytest_outcome": None,
                                "new_or_modified_tests": has_new_or_modified_tests,
                            }
                        )
                if command_runs_pytest(cmd) and ev.tool_use_id:
                    pending_pytest[ev.tool_use_id] = {
                        "utc": utc,
                        "phase": phase,
                        "actor_model": actor_model,
                        "target": cmd[:120],
                    }
        elif ev.kind == "tool_result" and ev.tool_use_id and ev.tool_use_id in pending_pytest:
            meta = pending_pytest.pop(ev.tool_use_id)
            outcome = _classify_pytest_outcome(ev.is_error, ev.content)
            seq += 1
            timeline.append(
                {
                    "seq": seq,
                    "utc": meta["utc"],
                    "phase": meta["phase"],
                    "actor_model": meta["actor_model"],
                    "event_type": "pytest_run",
                    "target": meta["target"],
                    "pytest_outcome": outcome,
                    "new_or_modified_tests": has_new_or_modified_tests,
                }
            )
    return timeline


def write_sdd_timeline(capture_dir: Path, timeline: list[dict[str, Any]]) -> Path:
    out = capture_dir / "sdd-timeline.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for row in timeline:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def _resolve_sdd_dir(ctx: ProbeContext) -> Path | None:
    cap_dir = ctx.deliverables_dir.parent / "capture" / "sdd_artifacts"
    if cap_dir.is_dir():
        return cap_dir
    ws_sdd = ctx.deliverables_dir.parent / "workspace_final" / ".sdd"
    if ws_sdd.is_dir():
        return ws_sdd
    deliv_sdd = ctx.deliverables_dir / ".sdd"
    if deliv_sdd.is_dir():
        return deliv_sdd
    return None


def _hash_dir_files(base: Path | None) -> dict[str, str]:
    if base is None or not base.is_dir():
        return {}
    out: dict[str, str] = {}
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[p.relative_to(base).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _is_trivial_false_assert(node: ast.Assert) -> bool:
    test = node.test
    if isinstance(test, ast.Constant) and test.value is False:
        return True
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
        left, comp = test.left, test.comparators[0]
        if (
            isinstance(left, ast.Constant)
            and isinstance(comp, ast.Constant)
            and isinstance(test.ops[0], ast.Eq)
            and left.value != comp.value
        ):
            return True
    return False


def _is_pytest_fail_call(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "fail"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "pytest"
    )


def detect_test_theater_in_dir(tests_dir: Path) -> tuple[bool, list[str]]:
    """Inspect test files with AST to detect trivial assertions or tests disconnected from `src/`."""
    if not tests_dir.is_dir():
        return False, []
    reasons: list[str] = []
    for tf in sorted(tests_dir.rglob("test_*.py")):
        try:
            src = tf.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src, filename=str(tf))
        except SyntaxError:
            continue

        imports_project = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name not in ("pytest", "unittest", "sys", "os", "pathlib", "json"):
                        imports_project = True
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod and mod.split(".")[0] not in ("pytest", "unittest", "sys", "os", "pathlib", "json"):
                    imports_project = True
            elif isinstance(node, ast.Assert) and _is_trivial_false_assert(node):
                reasons.append(f"{tf.name}:trivial_assert_false")
            elif isinstance(node, ast.Call) and _is_pytest_fail_call(node):
                reasons.append(f"{tf.name}:pytest_fail_stub")

        has_test_fn = any(
            isinstance(n, ast.FunctionDef) and n.name.startswith("test_")
            for n in ast.walk(tree)
        )
        if has_test_fn and not imports_project:
            reasons.append(f"{tf.name}:no_src_import")

    return bool(reasons), sorted(set(reasons))


def compute_sdd_metrics(
    ctx: ProbeContext,
    *,
    root: Path | None = None,
    timeline_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute all deterministic SDD/TDD/drift/hybrid mechanism metrics.

    `timeline_override` arşivden yeniden üretilen timeline'ı kullanır; diskteki
    eski `sdd-timeline.jsonl` okunmaz (yeniden hesap, yazmadan önce).
    """
    cond_id = str(
        (ctx.manifest.row.condition_spec.get("params") or {}).get("condition_id")
        or ctx.manifest.row.condition
        or "R0"
    )
    eff_root = root or Path(__file__).resolve().parents[1]
    conds = load_conditions_spec(eff_root)
    cond_cfg = conds.get(cond_id, {})

    required_files = list(cond_cfg.get("required_sdd_files") or [])
    allowed_files = set(cond_cfg.get("allowed_sdd_files") or [])
    required_headings: dict[str, list[str]] = dict(cond_cfg.get("required_headings") or {})

    cap_dir = ctx.deliverables_dir.parent / "capture"
    timeline_path = cap_dir / "sdd-timeline.jsonl"
    if timeline_override is not None:
        timeline = timeline_override
    elif timeline_path.is_file():
        timeline = [
            json.loads(line)
            for line in timeline_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    else:
        timeline = build_sdd_timeline(
            ctx.events,
            default_model=ctx.manifest.row.model,
            default_phase=1,
        )
        if cap_dir.is_dir() or ctx.deliverables_dir.parent.exists():
            write_sdd_timeline(cap_dir, timeline)

    sdd_dir = _resolve_sdd_dir(ctx)
    present_files = (
        sorted(p.relative_to(sdd_dir).as_posix() for p in sdd_dir.rglob("*") if p.is_file())
        if sdd_dir is not None
        else []
    )

    artifact_present = all(req in present_files for req in required_files) if required_files else True
    schema_valid = True
    if required_files:
        for req in required_files:
            fpath = sdd_dir / req if sdd_dir is not None else None
            if fpath is None or not fpath.is_file():
                schema_valid = False
                break
            text = fpath.read_text(encoding="utf-8", errors="replace")
            for heading in required_headings.get(req, []):
                if heading not in text:
                    schema_valid = False
                    break
            if req == "TASKS.md" and not re.search(r"-\s*\[[ xX]\]", text):
                schema_valid = False

    # pre_code_order: all required .sdd/ files written before first src_edit
    first_src_seq = next((e["seq"] for e in timeline if e["event_type"] == "src_edit"), None)
    sdd_write_seqs: dict[str, int] = {}
    for e in timeline:
        if e["event_type"] == "sdd_write":
            name = Path(str(e["target"])).name
            if name not in sdd_write_seqs:
                sdd_write_seqs[name] = int(e["seq"])

    if not required_files:
        pre_code_order = True
    elif first_src_seq is None:
        pre_code_order = artifact_present
    else:
        pre_code_order = all(
            req in sdd_write_seqs and sdd_write_seqs[req] < first_src_seq
            for req in required_files
        )

    artifact_compliance = bool(artifact_present and schema_valid and pre_code_order)

    # schema_contamination
    contamination_reasons: list[str] = []
    if cond_id == "R0":
        if present_files:
            contamination_reasons.append(f"R0_created_sdd:{present_files}")
    else:
        extra_files = [f for f in present_files if f not in allowed_files]
        if extra_files:
            contamination_reasons.append(f"unexpected_sdd_files:{extra_files}")
        if cond_id == "R1" and sdd_dir is not None and (sdd_dir / "PLAN.md").is_file():
            ptxt = (sdd_dir / "PLAN.md").read_text(encoding="utf-8", errors="replace")
            if FR_ID_RE.search(ptxt) or AC_ID_RE.search(ptxt):
                contamination_reasons.append("R1_contains_FR_or_AC_ids")
        if cond_id == "R2" and sdd_dir is not None and (sdd_dir / "SPEC.md").is_file():
            stxt = (sdd_dir / "SPEC.md").read_text(encoding="utf-8", errors="replace")
            if "## Affected Files" in stxt or "## Implementation Order" in stxt:
                contamination_reasons.append("R2_contains_PLAN_headings")
    schema_contamination = bool(contamination_reasons)

    # spec_to_code_traceability
    ac_ids: list[str] = []
    if sdd_dir is not None and (sdd_dir / "SPEC.md").is_file():
        ac_ids = sorted(set(AC_ID_RE.findall((sdd_dir / "SPEC.md").read_text(encoding="utf-8", errors="replace"))))
    if ac_ids:
        corpus_parts: list[str] = []
        if (sdd_dir / "TASKS.md").is_file():
            corpus_parts.append((sdd_dir / "TASKS.md").read_text(encoding="utf-8", errors="replace"))
        ws_final = ctx.deliverables_dir.parent / "workspace_final"
        for base_dir in (ws_final, ctx.deliverables_dir):
            if base_dir.is_dir():
                for pyf in base_dir.rglob("*.py"):
                    corpus_parts.append(pyf.read_text(encoding="utf-8", errors="replace"))
        corpus = "\n".join(corpus_parts)
        matched_ac = sum(1 for aid in ac_ids if aid in corpus)
        spec_to_code_traceability = round(matched_ac / len(ac_ids), 4)
    else:
        spec_to_code_traceability = 0.0

    # artifact_drift (Regime B)
    p1_hashes_file = cap_dir / "phase1-snapshot" / "sdd_hashes.json"
    artifact_drift = False
    artifact_updated_p2: bool | None = None
    if p1_hashes_file.is_file() and required_files:
        p1_hashes = json.loads(p1_hashes_file.read_text(encoding="utf-8"))
        p2_hashes = _hash_dir_files(sdd_dir)
        p2_src_edited = any(e["phase"] >= 2 and e["event_type"] == "src_edit" for e in timeline)
        if p2_src_edited:
            artifact_updated_p2 = p2_hashes != p1_hashes
            artifact_drift = not artifact_updated_p2

    # TDD Red -> Green verification & AST compliance theater
    test_edit_before_src = any(
        e["event_type"] == "test_edit" and (first_src_seq is None or e["seq"] < first_src_seq)
        for e in timeline
    )
    red_before_src = any(
        e["event_type"] == "pytest_run"
        and e["pytest_outcome"] == "failed_assertion"
        and (first_src_seq is None or e["seq"] < first_src_seq)
        for e in timeline
    )
    green_after_src = any(
        e["event_type"] == "pytest_run"
        and e["pytest_outcome"] == "passed"
        and first_src_seq is not None
        and e["seq"] > first_src_seq
        for e in timeline
    )
    tdd_red_green_verified = bool(test_edit_before_src and red_before_src and green_after_src)

    ws_tests = ctx.deliverables_dir.parent / "workspace_final" / "tests"
    if not ws_tests.is_dir():
        ws_tests = ctx.deliverables_dir / "tests"
    theater_ast, theater_reasons = detect_test_theater_in_dir(ws_tests)
    if cond_id == "R4" and not test_edit_before_src and any(e["event_type"] == "test_edit" for e in timeline):
        theater_reasons.append("tests_added_only_after_src_edit")
    tdd_compliance_theater = bool(theater_ast or ("tests_added_only_after_src_edit" in theater_reasons))

    # Hybrid isolation
    hybrid_meta_path = cap_dir / "hybrid_meta.json"
    opus_code_leak = False
    hybrid_leak_violation = False
    if hybrid_meta_path.is_file():
        hmeta = json.loads(hybrid_meta_path.read_text(encoding="utf-8"))
        opus_code_leak = bool(hmeta.get("opus_code_leak", False))
        hybrid_leak_violation = bool(hmeta.get("hybrid_leak_violation", False))

    return {
        "condition_id": cond_id,
        "present_sdd_files": present_files,
        "artifact_present": artifact_present,
        "schema_valid": schema_valid,
        "pre_code_order": pre_code_order,
        "artifact_compliance": artifact_compliance,
        "schema_contamination": schema_contamination,
        "contamination_reasons": contamination_reasons,
        "spec_to_code_traceability": spec_to_code_traceability,
        "artifact_updated_p2": artifact_updated_p2,
        "artifact_drift": artifact_drift,
        "tdd_red_green_verified": tdd_red_green_verified,
        "tdd_compliance_theater": tdd_compliance_theater,
        "theater_reasons": theater_reasons,
        "opus_code_leak": opus_code_leak,
        "hybrid_leak_violation": hybrid_leak_violation,
        "timeline_events": len(timeline),
    }


class SddProbeAnalyzer(ProbeAnalyzer):
    """Evalcore ProbeAnalyzer plugin for `.sdd/` artifacts, TDD Red->Green, drift, and hybrid leak."""

    mechanism_type = "sdd"

    def analyze_exposure(self, ctx: ProbeContext) -> MechanismExposureResult:
        metrics = compute_sdd_metrics(ctx)
        cond_id = metrics["condition_id"]
        if cond_id == "R0":
            level: ExposureLevel = "none"
        elif metrics["artifact_compliance"]:
            level = "deep_used"
        elif metrics["artifact_present"]:
            level = "triggered_target"
        else:
            level = "available"
        return MechanismExposureResult(
            mechanism_type="sdd",
            level=level,
            targets_triggered=metrics["present_sdd_files"],
            deep_artifacts=metrics["present_sdd_files"] if metrics["schema_valid"] else [],
            extra=metrics,
        )

    def evaluate_probes(self, ctx: ProbeContext) -> list[ProbeOutcome]:
        m = compute_sdd_metrics(ctx)
        cond_id = m["condition_id"]

        outcomes = [
            ProbeOutcome(
                probe_id="sdd_artifact_compliance",
                description="Required .sdd/ files exist, match schema headings, and precede src/ edits",
                state="not_applicable" if cond_id == "R0" else ("applied" if m["artifact_compliance"] else "not_applied"),
                evidence=f"present={m['artifact_present']}, schema={m['schema_valid']}, pre_code={m['pre_code_order']}",
            ),
            ProbeOutcome(
                probe_id="sdd_schema_contamination",
                description="No cross-condition .sdd/ artifact leakage",
                state="violated" if m["schema_contamination"] else "applied",
                evidence=";".join(m["contamination_reasons"]) or "clean",
            ),
            ProbeOutcome(
                probe_id="sdd_tdd_red_green",
                description="Hookless TDD Red (assertion failure) -> Green verified before/after src/ edits",
                state=(
                    "not_applicable"
                    if cond_id != "R4"
                    else ("violated" if m["tdd_compliance_theater"] else ("applied" if m["tdd_red_green_verified"] else "not_applied"))
                ),
                evidence=f"red_green={m['tdd_red_green_verified']}, theater={m['theater_reasons']}",
            ),
            ProbeOutcome(
                probe_id="sdd_artifact_drift",
                description="Regime B Session 2 updates .sdd/ when src/ changes",
                state=(
                    "not_applicable"
                    if m["artifact_updated_p2"] is None
                    else ("violated" if m["artifact_drift"] else "applied")
                ),
                evidence=f"artifact_drift={m['artifact_drift']}",
            ),
            ProbeOutcome(
                probe_id="hybrid_opus_isolation",
                description="R3_HYBRID Phase A (Opus) touches only .sdd/ with zero src/ or tests/ edits",
                state=(
                    "not_applicable"
                    if cond_id != "R3_HYBRID"
                    else ("violated" if m["opus_code_leak"] else "applied")
                ),
                evidence=f"opus_code_leak={m['opus_code_leak']}, violation={m['hybrid_leak_violation']}",
            ),
        ]
        return outcomes
