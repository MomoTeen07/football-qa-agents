"""Reconstruction explicite de la stack de test isolée (bouton Telegram).

Lance ``docker compose ... up --build -d --wait`` sur ``infra/docker-compose.test.yml``
— uniquement après action explicite de l'utilisateur. Aucune écriture dans la
base réelle, aucun secret dans les retours.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT, Settings
from app.security import known_secrets
from app.tools.redaction import redact_text

SYNC_PROJECT = "football-qa-test"
SYNC_COMPOSE_FILE = PROJECT_ROOT / "infra" / "docker-compose.test.yml"
MAX_DETAIL_CHARS = 400

DockerRunner = Callable[[list[str], Path, float], Any]


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    duration_s: float
    detail: str


def sync_command(compose_file: Path | None = None) -> list[str]:
    compose = compose_file or SYNC_COMPOSE_FILE
    return [
        "docker",
        "compose",
        "-f",
        str(compose),
        "-p",
        SYNC_PROJECT,
        "up",
        "--build",
        "-d",
        "--wait",
    ]


def _default_runner(command: list[str], cwd: Path, timeout: float) -> Any:
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _clean_detail(text: str, settings: Settings) -> str:
    redacted = redact_text((text or "").strip(), known_secrets(settings))
    return redacted[-MAX_DETAIL_CHARS:]


def sync_test_stack(
    settings: Settings, *, runner: DockerRunner | None = None
) -> SyncResult:
    """Reconstruit la stack de test ; ne lève pas pour cause d'échec Docker."""

    command = sync_command()
    started = time.monotonic()
    run = runner or _default_runner
    try:
        completed = run(command, PROJECT_ROOT, settings.change_sync_timeout_seconds)
    except FileNotFoundError:
        return SyncResult(
            False,
            time.monotonic() - started,
            "docker est introuvable sur cette machine.",
        )
    except subprocess.TimeoutExpired:
        return SyncResult(
            False,
            time.monotonic() - started,
            "La reconstruction de la stack de test a expiré.",
        )
    except OSError as exc:
        return SyncResult(
            False,
            time.monotonic() - started,
            f"Commande docker impossible ({type(exc).__name__}).",
        )

    duration = time.monotonic() - started
    returncode = getattr(completed, "returncode", 1)
    if returncode == 0:
        return SyncResult(
            True, duration, "Stack de test reconstruite et démarrée."
        )
    output = ""
    for attribute in ("stderr", "stdout"):
        value = getattr(completed, attribute, "") or ""
        if value.strip():
            output = value
            break
    detail = _clean_detail(output, settings) or (
        f"docker compose a échoué (code {returncode})."
    )
    return SyncResult(False, duration, detail)
