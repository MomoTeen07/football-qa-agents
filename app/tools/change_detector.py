"""Détecteur de changements (POC) pour le dépôt de l'application cible.

Compare l'état courant d'un dépôt Git local (ou de sa branche distante après
`git fetch`) au dernier état enregistré dans ``workspace/change_state.json`` :
commits, fichiers modifiés et différences OpenAPI. Aucune exécution de test,
aucune écriture dans le dépôt cible, aucun secret dans les sorties.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.security import (
    ensure_within,
    known_secrets,
    redact_structure,
    validate_git_ref,
)
from app.tools.redaction import redact_text

SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,64}$")
MAX_COMMITS = 20
MAX_FILES = 200
MAX_DIFF_CHARS = 20000
OPENAPI_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head"}
)


class ChangeDetectionError(RuntimeError):
    """Dépôt cible introuvable ou révision Git inexploitable."""


@dataclass(frozen=True)
class FileChange:
    status: str
    path: str
    zone: str

    def to_dict(self) -> dict[str, str]:
        return {"status": self.status, "path": self.path, "zone": self.zone}


@dataclass
class OpenApiChanges:
    compared: bool = False
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "added": list(self.added),
            "removed": list(self.removed),
            "changed": list(self.changed),
            "note": self.note,
        }


@dataclass
class ChangeReport:
    repo_dir: str
    head_ref: str
    head_sha: str
    base_sha: str | None
    baseline_kind: str
    commits: list[str] = field(default_factory=list)
    files: list[FileChange] = field(default_factory=list)
    openapi: OpenApiChanges = field(default_factory=OpenApiChanges)
    warnings: list[str] = field(default_factory=list)
    openapi_spec: dict[str, Any] | None = field(
        default=None, repr=False, compare=False
    )
    diff: str = field(default="", repr=False, compare=False)

    @property
    def zones(self) -> list[str]:
        return sorted({change.zone for change in self.files})

    def to_dict(self, *, include_diff: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "repo_dir": self.repo_dir,
            "head_ref": self.head_ref,
            "head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "baseline_kind": self.baseline_kind,
            "commits": list(self.commits),
            "files": [change.to_dict() for change in self.files],
            "zones": self.zones,
            "openapi": self.openapi.to_dict(),
            "warnings": list(self.warnings),
        }
        if include_diff:
            payload["diff"] = self.diff
        return payload


def classify_path(path: str) -> str:
    """Classe un chemin modifié par zone fonctionnelle de l'application."""

    normalized = path.replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized.removeprefix("./")
    if normalized.startswith("backend/"):
        return "api"
    if normalized.startswith("frontend/"):
        return "ui"
    if normalized.startswith(("tests/", "postman/")):
        return "tests"
    if normalized.startswith("docs/") or normalized.lower().endswith(".md"):
        return "docs"
    if normalized.startswith(".github/") or normalized in {
        "pyproject.toml",
        "requirements.txt",
    }:
        return "ci"
    if (
        normalized.startswith("infra/")
        or normalized.startswith("docker")
        or "dockerfile" in normalized.lower()
    ):
        return "infra"
    return "other"


def parse_name_status(output: str) -> list[tuple[str, str]]:
    """Lit la sortie de ``git diff --name-status`` (renommages compris)."""

    items: list[tuple[str, str]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0].strip()
        if not status:
            continue
        if status[0] in {"R", "C"}:
            if len(parts) >= 3:
                items.append((status[0], parts[2].strip()))
        elif len(parts) >= 2:
            items.append((status[0], parts[1].strip()))
    return items


def iter_openapi_operations(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    operations: dict[str, dict[str, Any]] = {}
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return operations
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if (
                isinstance(method, str)
                and method.lower() in OPENAPI_METHODS
                and isinstance(operation, dict)
            ):
                operations[f"{method.upper()} {path}"] = operation
    return operations


def diff_openapi(
    previous: dict[str, Any] | None, current: dict[str, Any] | None
) -> OpenApiChanges:
    """Compare deux snapshots OpenAPI opération par opération."""

    if not isinstance(current, dict):
        return OpenApiChanges(
            compared=False, note="OpenAPI courant indisponible."
        )
    if not isinstance(previous, dict):
        return OpenApiChanges(
            compared=False, note="Aucune référence OpenAPI enregistrée."
        )

    previous_ops = iter_openapi_operations(previous)
    current_ops = iter_openapi_operations(current)
    added = sorted(set(current_ops) - set(previous_ops))
    removed = sorted(set(previous_ops) - set(current_ops))
    changed = sorted(
        key
        for key in set(previous_ops) & set(current_ops)
        if json.dumps(previous_ops[key], sort_keys=True, ensure_ascii=False)
        != json.dumps(current_ops[key], sort_keys=True, ensure_ascii=False)
    )
    return OpenApiChanges(
        compared=True,
        added=added,
        removed=removed,
        changed=changed,
    )


def state_path(settings: Settings) -> Path:
    """Chemin du fichier d'état, confiné au dossier de travail."""

    workspace = Path(settings.workspace_dir).resolve()
    raw = getattr(settings, "change_state_path", None)
    candidate = Path(raw) if raw else workspace / "change_state.json"
    return ensure_within(workspace, candidate)


def load_state(settings: Settings) -> dict[str, Any]:
    try:
        data = json.loads(state_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(settings: Settings, payload: dict[str, Any]) -> Path:
    path = state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    redacted = redact_structure(payload, known_secrets(settings))
    path.write_text(
        json.dumps(redacted, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def pending_change_payload(report: ChangeReport) -> dict[str, Any] | None:
    """Décrit les changements à tester après synchronisation de la stack.

    La référence ``last_sha`` avance dès la synchronisation ; cette plage
    conservée dans l'état permet à ``/testchange`` de savoir précisément ce
    qui a changé même si la détection courante ne voit plus rien.
    """

    if not report.files and not report.openapi.has_changes:
        return None
    zones = report.zones
    api_touched = "api" in zones or report.openapi.has_changes
    ui_touched = "ui" in zones
    return {
        "base_sha": report.base_sha,
        "head_sha": report.head_sha,
        "api": api_touched,
        "ui": ui_touched,
        "zones": zones,
        "files": [change.to_dict() for change in report.files[:MAX_FILES]],
        "detected_at": datetime.now(timezone.utc).isoformat(),
    }


def clear_pending_change(
    settings: Settings, *, head_sha: str | None = None
) -> bool:
    """Retire la plage de changements en attente (après test ou ignition)."""

    state = load_state(settings)
    pending = state.get("pending_change")
    if not isinstance(pending, dict):
        return False
    if head_sha is not None and pending.get("head_sha") != head_sha:
        return False
    payload = {key: value for key, value in state.items() if key != "pending_change"}
    _write_state(settings, payload)
    return True


def record_baseline(
    settings: Settings, report: ChangeReport, *, synced: bool = False
) -> Path:
    """Enregistre le SHA courant et le snapshot OpenAPI comme référence.

    À n'appeler qu'après validation explicite de l'utilisateur. Avec
    ``synced=True``, la révision est aussi marquée comme construite dans la
    stack de test (``synced_sha``). Les changements couverts par cette
    synchronisation sont conservés dans ``pending_change`` pour
    ``/testchange``.
    """

    existing = load_state(settings)
    now = datetime.now(timezone.utc).isoformat()
    payload: dict[str, Any] = {
        "version": 2,
        "repo": report.repo_dir,
        "last_sha": report.head_sha,
        "recorded_at": now,
        "openapi": report.openapi_spec,
    }
    if synced:
        payload["synced_sha"] = report.head_sha
        payload["synced_at"] = now
        pending = pending_change_payload(report)
        if pending is not None:
            payload["pending_change"] = pending
        elif isinstance(existing.get("pending_change"), dict):
            payload["pending_change"] = existing["pending_change"]
    elif isinstance(existing.get("synced_sha"), str):
        payload["synced_sha"] = existing["synced_sha"]
        if isinstance(existing.get("synced_at"), str):
            payload["synced_at"] = existing["synced_at"]
        if isinstance(existing.get("pending_change"), dict):
            payload["pending_change"] = existing["pending_change"]
    return _write_state(settings, payload)


def acknowledge_changes(settings: Settings, report: ChangeReport) -> Path:
    """Marque les changements comme vus sans reconstruire la stack de test.

    Seul ``last_sha`` avance (base de comparaison du prochain aperçu) ; le
    snapshot OpenAPI et ``synced_sha`` restent ceux de la dernière stack
    réellement construite.
    """

    existing = load_state(settings)
    payload: dict[str, Any] = {
        "version": 2,
        "repo": report.repo_dir,
        "last_sha": report.head_sha,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "openapi": existing.get("openapi"),
    }
    if isinstance(existing.get("synced_sha"), str):
        payload["synced_sha"] = existing["synced_sha"]
    if isinstance(existing.get("synced_at"), str):
        payload["synced_at"] = existing["synced_at"]
    return _write_state(settings, payload)


class ChangeDetector:
    """Détecteur de changements en lecture seule sur le dépôt cible."""

    def __init__(
        self,
        settings: Settings,
        *,
        repo_dir: Path | str | None = None,
        remote: str | None = None,
        branch: str | None = None,
        openapi_fetcher: Callable[[], dict[str, Any]] | None = None,
        timeout: float | None = None,
    ) -> None:
        self.settings = settings
        self.repo_dir = Path(
            repo_dir if repo_dir is not None else settings.change_repo_dir
        )
        self.remote = validate_git_ref(
            remote if remote is not None else settings.change_remote,
            label="remote Git",
        )
        self.branch = validate_git_ref(
            branch if branch is not None else settings.change_branch,
            label="branche",
        )
        self._openapi_fetcher = openapi_fetcher
        self._timeout = (
            timeout if timeout is not None else settings.change_timeout_seconds
        )

    def _run_git(
        self, repo: Path, *args: str
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["git", *args],
                cwd=repo,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self._timeout,
                check=False,
            )
        except FileNotFoundError:
            raise ChangeDetectionError(
                "git est introuvable sur cette machine."
            ) from None
        except subprocess.TimeoutExpired:
            raise ChangeDetectionError(
                "Une commande git a expiré avant de répondre."
            ) from None
        except OSError as exc:
            raise ChangeDetectionError(
                f"Commande git impossible ({type(exc).__name__})."
            ) from None

    def _fetch_openapi(self) -> dict[str, Any]:
        if self._openapi_fetcher is not None:
            return self._openapi_fetcher()
        url = f"{self.settings.test_api_url.rstrip('/')}/openapi.json"
        response = httpx.get(url, timeout=self._timeout)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("OpenAPI invalide")
        return payload

    def detect(self, *, fetch: bool = True) -> ChangeReport:
        warnings: list[str] = []
        top = self._run_git(self.repo_dir, "rev-parse", "--show-toplevel")
        if top.returncode != 0 or not top.stdout.strip():
            raise ChangeDetectionError(
                f"Dépôt Git introuvable : {self.repo_dir}"
            )
        repo_path = Path(top.stdout.strip())

        head_ref = "HEAD"
        if fetch:
            remote_url = self._run_git(
                repo_path, "remote", "get-url", self.remote
            )
            if remote_url.returncode != 0:
                warnings.append(
                    f"Remote Git « {self.remote} » absent : "
                    "comparaison sur la copie locale."
                )
            else:
                try:
                    fetched = self._run_git(
                        repo_path,
                        "fetch",
                        "--no-tags",
                        self.remote,
                        self.branch,
                    )
                except ChangeDetectionError as exc:
                    warnings.append(f"git fetch ignoré : {exc}")
                else:
                    if fetched.returncode == 0:
                        remote_ref = f"{self.remote}/{self.branch}"
                        check = self._run_git(
                            repo_path,
                            "rev-parse",
                            "--verify",
                            f"{remote_ref}^{{commit}}",
                        )
                        if check.returncode == 0 and check.stdout.strip():
                            head_ref = remote_ref
                    else:
                        warnings.append(
                            "git fetch a échoué : comparaison sur la copie "
                            "locale."
                        )

        head = self._run_git(
            repo_path, "rev-parse", "--verify", f"{head_ref}^{{commit}}"
        )
        if head.returncode != 0 or not head.stdout.strip():
            raise ChangeDetectionError("Révision Git courante introuvable.")
        head_sha = head.stdout.strip()

        state = load_state(self.settings)
        last_sha = state.get("last_sha")
        base_sha: str | None = None
        baseline_kind = "initial"
        if isinstance(last_sha, str) and SHA_PATTERN.fullmatch(last_sha):
            exists = self._run_git(
                repo_path, "rev-parse", "--verify", f"{last_sha}^{{commit}}"
            )
            if exists.returncode == 0:
                base_sha = last_sha
                baseline_kind = "recorded"
        if base_sha is None:
            parent = self._run_git(
                repo_path, "rev-parse", "--verify", f"{head_ref}~1^{{commit}}"
            )
            if parent.returncode == 0 and parent.stdout.strip():
                base_sha = parent.stdout.strip()
                baseline_kind = "previous_commit"
                warnings.append(
                    "Aucune référence enregistrée : comparaison avec le "
                    "commit précédent."
                )

        files: list[FileChange] = []
        if base_sha is not None:
            diff = self._run_git(
                repo_path,
                "diff",
                "--name-status",
                "--find-renames",
                f"{base_sha}..{head_sha}",
            )
            if diff.returncode == 0:
                files = [
                    FileChange(
                        status=status, path=path, zone=classify_path(path)
                    )
                    for status, path in parse_name_status(diff.stdout)
                ][:MAX_FILES]
            else:
                warnings.append("Diff Git indisponible.")
        else:
            listing = self._run_git(
                repo_path, "ls-tree", "-r", "--name-only", head_sha
            )
            if listing.returncode == 0:
                files = [
                    FileChange(status="A", path=path, zone=classify_path(path))
                    for path in listing.stdout.splitlines()
                    if path.strip()
                ][:MAX_FILES]

        commits: list[str] = []
        if base_sha is not None:
            log = self._run_git(
                repo_path,
                "log",
                "--oneline",
                "--no-decorate",
                f"--max-count={MAX_COMMITS}",
                f"{base_sha}..{head_sha}",
            )
            if log.returncode == 0:
                commits = [
                    line.strip()
                    for line in log.stdout.splitlines()
                    if line.strip()
                ]

        diff_text = ""
        if base_sha is not None:
            patch = self._run_git(
                repo_path,
                "diff",
                "--no-color",
                "--unified=2",
                f"{base_sha}..{head_sha}",
            )
        else:
            patch = self._run_git(
                repo_path,
                "show",
                "--format=",
                "--no-color",
                "--unified=2",
                head_sha,
            )
        if patch.returncode == 0:
            diff_text = redact_text(
                patch.stdout, known_secrets(self.settings)
            )
            if len(diff_text) > MAX_DIFF_CHARS:
                diff_text = (
                    diff_text[:MAX_DIFF_CHARS].rstrip()
                    + "\n… (diff tronqué)"
                )
        else:
            warnings.append("Diff Git détaillé indisponible.")

        previous_spec = (
            state.get("openapi") if isinstance(state.get("openapi"), dict) else None
        )
        current_spec: dict[str, Any] | None = None
        try:
            fetched_spec = self._fetch_openapi()
        except Exception as exc:
            openapi_changes = OpenApiChanges(
                compared=False,
                note=(
                    "OpenAPI de la stack de test indisponible "
                    f"({type(exc).__name__})."
                ),
            )
        else:
            if isinstance(fetched_spec, dict):
                current_spec = fetched_spec
                openapi_changes = diff_openapi(previous_spec, current_spec)
            else:
                openapi_changes = OpenApiChanges(
                    compared=False,
                    note="OpenAPI de la stack de test invalide.",
                )

        return ChangeReport(
            repo_dir=str(repo_path),
            head_ref=head_ref,
            head_sha=head_sha,
            base_sha=base_sha,
            baseline_kind=baseline_kind,
            commits=commits,
            files=files,
            openapi=openapi_changes,
            warnings=warnings,
            openapi_spec=current_spec,
            diff=diff_text,
        )
