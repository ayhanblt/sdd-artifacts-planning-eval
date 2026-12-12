"""Capture politikası: container'ın görmemesi gereken host-only kayıtlar.

`evalcore.sandbox` her turda `capture/command.json` yazıyor ve `capture/` dizinini container'a
`/capture` olarak bağlıyor; bu yüzden denek ajan kendi model adını/effort'unu ve CLI argümanlarını
görebiliyordu (körlük ihlali). evalcore'a dokunmadan, bizim katmanda çözülür:

1. Adım çalışmadan önce `capture/command.json` bir **symlink** olarak host-only dosyaya bağlanır
   (`<attempt>/host-only/command.json`, mount edilmeyen dizin). evalcore yazdığında içerik host'a
   gider; container symlink'i görür ama hedefi container içinde yoktur → okuyamaz.
2. Adım (container) bittikten sonra symlink kaldırılır ve host kaydı `capture/command.json` olarak
   **host tarafında** yazılır; böylece capture bütünlüğü ve izlenebilirlik korunur.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

HOST_ONLY_DIRNAME = "host-only"
COMMAND_FILENAME = "command.json"


def host_only_dir(capture_dir: Path) -> Path:
    """Mount edilmeyen host dizini (attempt dizini altında)."""
    return Path(capture_dir).parent / HOST_ONLY_DIRNAME


def wrap_host_only_command(step_runner: Callable[..., Any]) -> Callable[..., Any]:
    """Step runner'ı sarar: `command.json` container'a sızmaz, sonra host'ta yazılır."""

    def _wrapped(spec: Any, capture_dir: Path, *args: Any, **kwargs: Any) -> Any:
        capture = Path(capture_dir)
        capture.mkdir(parents=True, exist_ok=True)
        host_dir = host_only_dir(capture)
        host_dir.mkdir(parents=True, exist_ok=True)
        host_record = host_dir / COMMAND_FILENAME
        target = capture / COMMAND_FILENAME
        if host_record.exists():
            host_record.unlink()
        if target.exists() or target.is_symlink():
            target.unlink()
        target.symlink_to(host_record)
        try:
            result = step_runner(spec, capture, *args, **kwargs)
        finally:
            if target.is_symlink():
                target.unlink()
            # Container bittikten sonra kayıt host tarafından capture'a yazılır.
            if host_record.is_file():
                shutil.copy2(host_record, target)
        return result

    return _wrapped
