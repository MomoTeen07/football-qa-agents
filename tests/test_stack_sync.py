from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from app.config import PROJECT_ROOT, Settings
from app.tools.stack_sync import sync_command, sync_test_stack


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "workspace_dir": tmp_path / "workspace",
        "change_sync_timeout_seconds": 30,
    }
    values.update(overrides)
    return Settings(**values)


def test_sync_command_rebuilds_test_stack() -> None:
    command = sync_command()
    assert command[:2] == ["docker", "compose"]
    assert command[2:4] == ["-f", str(PROJECT_ROOT / "infra" / "docker-compose.test.yml")]
    assert command[4:] == [
        "-p",
        "football-qa-test",
        "up",
        "--build",
        "-d",
        "--wait",
    ]


def test_sync_success_returns_ok_and_passes_timeout(tmp_path: Path) -> None:
    calls: list[tuple[list[str], Path, float]] = []

    def runner(command: list[str], cwd: Path, timeout: float):
        calls.append((command, cwd, timeout))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    result = sync_test_stack(make_settings(tmp_path), runner=runner)

    assert result.ok is True
    assert "reconstruite" in result.detail
    assert calls and calls[0][1] == PROJECT_ROOT
    assert calls[0][2] == 30


def test_sync_failure_redacts_secrets_and_truncates(tmp_path: Path) -> None:
    secret = "telegram-secret-xyz"

    def runner(command: list[str], cwd: Path, timeout: float):
        return SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="x" * 800 + f" build failed token={secret}",
        )

    settings = make_settings(tmp_path, telegram_bot_token=secret)
    result = sync_test_stack(settings, runner=runner)

    assert result.ok is False
    assert secret not in result.detail
    assert "[redacted]" in result.detail
    assert len(result.detail) <= 400


def test_sync_failure_without_output_uses_return_code(tmp_path: Path) -> None:
    def runner(command: list[str], cwd: Path, timeout: float):
        return SimpleNamespace(returncode=7, stdout="", stderr="")

    result = sync_test_stack(make_settings(tmp_path), runner=runner)

    assert result.ok is False
    assert "code 7" in result.detail


def test_sync_missing_docker_is_reported(tmp_path: Path) -> None:
    def runner(command: list[str], cwd: Path, timeout: float):
        raise FileNotFoundError("docker")

    result = sync_test_stack(make_settings(tmp_path), runner=runner)

    assert result.ok is False
    assert "introuvable" in result.detail


def test_sync_timeout_is_reported(tmp_path: Path) -> None:
    def runner(command: list[str], cwd: Path, timeout: float):
        raise subprocess.TimeoutExpired(command, timeout)

    result = sync_test_stack(make_settings(tmp_path), runner=runner)

    assert result.ok is False
    assert "expiré" in result.detail
