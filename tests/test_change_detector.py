from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.tools.change_detector import (
    ChangeDetector,
    acknowledge_changes,
    classify_path,
    clear_pending_change,
    diff_openapi,
    load_state,
    parse_name_status,
    record_baseline,
    state_path,
)


def run_git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return completed.stdout


def init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "Football"
    repo.mkdir()
    run_git(repo, "init", "-q")
    run_git(repo, "config", "user.name", "QA Tests")
    run_git(repo, "config", "user.email", "qa@example.com")
    run_git(repo, "config", "commit.gpgsign", "false")
    return repo


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    for relative, content in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", message)
    return run_git(repo, "rev-parse", "HEAD").strip()


def make_settings(tmp_path: Path, repo: Path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "workspace_dir": tmp_path / "workspace",
        "change_repo_dir": repo,
        "change_remote": "origin",
        "change_branch": "main",
        "real_agents_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def spec_with(operations: dict[str, str]) -> dict:
    paths: dict[str, dict] = {}
    for operation in operations:
        method, path = operation.split(" ", 1)
        paths.setdefault(path, {})[method.lower()] = {
            "summary": operations[operation],
            "responses": {"200": {"description": "ok"}},
        }
    return {"openapi": "3.1.0", "paths": paths}


SPEC_V1 = spec_with(
    {
        "GET /health": "Santé",
        "GET /api/football/leagues": "Lister les championnats",
        "GET /api/favorites": "Lister les favoris",
    }
)

SPEC_V2 = spec_with(
    {
        "GET /health": "Santé",
        "GET /api/football/leagues": "Lister les championnats (v2)",
        "GET /api/favorites": "Lister les favoris",
        "POST /api/favorites": "Ajouter un favori",
    }
)


@pytest.mark.parametrize(
    ("path", "zone"),
    [
        ("backend/app/api/favorites.py", "api"),
        ("backend/tests/test_security.py", "api"),
        ("frontend/src/App.jsx", "ui"),
        ("frontend/package.json", "ui"),
        ("tests/pytest/tests/test_favorites.py", "tests"),
        ("postman/collection.json", "tests"),
        ("docs/REPORT.md", "docs"),
        ("README.md", "docs"),
        (".github/workflows/ci.yml", "ci"),
        ("infra/squash/docker-compose.yml", "infra"),
        ("docker-compose.yml", "infra"),
        ("inconnu.txt", "other"),
    ],
)
def test_classify_path_maps_application_zones(path: str, zone: str) -> None:
    assert classify_path(path) == zone


def test_parse_name_status_handles_renames() -> None:
    output = "M\tbackend/app/api/a.py\nR100\told.py\tnew.py\nA\tdocs/x.md\n"
    assert parse_name_status(output) == [
        ("M", "backend/app/api/a.py"),
        ("R", "new.py"),
        ("A", "docs/x.md"),
    ]


def test_detects_changes_since_previous_commit_without_state(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    first = commit(
        repo,
        {
            "backend/app/api/football.py": "v1",
            "frontend/src/App.jsx": "v1",
        },
        "init",
    )
    second = commit(
        repo,
        {
            "backend/app/api/favorites.py": "code favoris",
            "frontend/src/App.jsx": "v2",
            "docs/CHANGELOG.md": "notes",
        },
        "feat: favoris",
    )
    settings = make_settings(tmp_path, repo)
    detector = ChangeDetector(
        settings, openapi_fetcher=lambda: SPEC_V2
    )

    report = detector.detect(fetch=False)

    assert report.baseline_kind == "previous_commit"
    assert report.base_sha == first
    assert report.head_sha == second
    assert report.head_ref == "HEAD"
    statuses = {change.path: change.status for change in report.files}
    assert statuses["backend/app/api/favorites.py"] == "A"
    assert statuses["frontend/src/App.jsx"] == "M"
    assert statuses["docs/CHANGELOG.md"] == "A"
    assert {"api", "ui", "docs"} <= set(report.zones)
    assert any("commit précédent" in warning for warning in report.warnings)
    assert report.commits and "feat: favoris" in report.commits[0]
    assert report.openapi.compared is False
    assert "Aucune référence OpenAPI" in report.openapi.note
    assert report.openapi_spec == SPEC_V2


def test_first_run_on_single_commit_lists_all_tracked_files(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    sha = commit(
        repo,
        {
            "backend/app/main.py": "app",
            "frontend/index.html": "<html></html>",
        },
        "init",
    )
    settings = make_settings(tmp_path, repo)
    report = ChangeDetector(
        settings, openapi_fetcher=lambda: SPEC_V1
    ).detect(fetch=False)

    assert report.baseline_kind == "initial"
    assert report.base_sha is None
    assert report.head_sha == sha
    assert {change.status for change in report.files} == {"A"}
    assert {change.path for change in report.files} == {
        "backend/app/main.py",
        "frontend/index.html",
    }


def test_recorded_baseline_scopes_detection_and_updates_on_record(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/api/a.py": "v1"}, "init")
    second = commit(
        repo,
        {"backend/app/api/favorites.py": "favoris v1"},
        "feat: favoris",
    )
    settings = make_settings(tmp_path, repo)
    detector = ChangeDetector(settings, openapi_fetcher=lambda: SPEC_V1)

    first_report = detector.detect(fetch=False)
    saved = record_baseline(settings, first_report)

    assert saved == (tmp_path / "workspace" / "change_state.json").resolve()
    state = load_state(settings)
    assert state["last_sha"] == second
    assert state["openapi"] == SPEC_V1

    third = commit(repo, {"docs/NOTES.md": "documentation"}, "docs: notes")
    detector_v2 = ChangeDetector(settings, openapi_fetcher=lambda: SPEC_V2)
    report = detector_v2.detect(fetch=False)

    assert report.baseline_kind == "recorded"
    assert report.base_sha == second
    assert report.head_sha == third
    assert [change.path for change in report.files] == ["docs/NOTES.md"]
    assert report.openapi.compared is True
    assert report.openapi.added == ["POST /api/favorites"]
    assert report.openapi.changed == ["GET /api/football/leagues"]
    assert report.openapi.removed == []
    # La détection ne modifie pas l'état : seul --record l'écrit.
    assert load_state(settings)["last_sha"] == second

    record_baseline(settings, report)
    updated = load_state(settings)
    assert updated["last_sha"] == third
    assert updated["openapi"] == SPEC_V2


def test_diff_openapi_reports_added_removed_and_changed() -> None:
    previous = spec_with(
        {
            "GET /a": "A",
            "GET /b": "B",
            "DELETE /c": "C",
        }
    )
    current = spec_with(
        {
            "GET /a": "A modifiée",
            "GET /b": "B",
            "POST /d": "D",
        }
    )
    changes = diff_openapi(previous, current)

    assert changes.compared is True
    assert changes.added == ["POST /d"]
    assert changes.removed == ["DELETE /c"]
    assert changes.changed == ["GET /a"]
    assert changes.has_changes is True
    assert diff_openapi(None, current).compared is False
    assert diff_openapi(previous, None).compared is False


def test_openapi_fetch_failure_degrades_gracefully(tmp_path: Path) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/main.py": "app"}, "init")

    def failing_fetch() -> dict:
        raise RuntimeError("stack arrêtée")

    settings = make_settings(tmp_path, repo)
    report = ChangeDetector(
        settings, openapi_fetcher=failing_fetch
    ).detect(fetch=False)

    assert report.openapi.compared is False
    assert "indisponible (RuntimeError)" in report.openapi.note
    assert report.files


def test_invalid_state_sha_falls_back_to_previous_commit(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/a.py": "v1"}, "init")
    second = commit(repo, {"backend/app/a.py": "v2"}, "fix")
    settings = make_settings(tmp_path, repo)
    path = state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last_sha": "--help"}), encoding="utf-8")

    report = ChangeDetector(
        settings, openapi_fetcher=lambda: SPEC_V1
    ).detect(fetch=False)

    assert report.baseline_kind == "previous_commit"
    assert report.head_sha == second
    assert [change.path for change in report.files] == ["backend/app/a.py"]


def test_state_path_is_confined_to_workspace(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        workspace_dir=tmp_path / "workspace",
        change_state_path=tmp_path / "outside.json",
    )
    with pytest.raises(ValueError):
        state_path(settings)


def test_record_baseline_redacts_known_secrets(tmp_path: Path) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/main.py": "app"}, "init")
    secret = "gemini-secret-xyz"
    spec = spec_with({"GET /health": f"documentation {secret}"})
    settings = make_settings(tmp_path, repo, gemini_api_key=secret)

    report = ChangeDetector(
        settings, openapi_fetcher=lambda: spec
    ).detect(fetch=False)
    saved = record_baseline(settings, report)

    text = saved.read_text(encoding="utf-8")
    assert secret not in text
    assert "[redacted]" in text


def test_synced_baseline_and_acknowledge_track_two_versions(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/api/a.py": "v1"}, "init")
    second = commit(repo, {"backend/app/api/favorites.py": "v1"}, "feat")
    settings = make_settings(tmp_path, repo)
    detector = ChangeDetector(settings, openapi_fetcher=lambda: SPEC_V1)

    report = detector.detect(fetch=False)
    record_baseline(settings, report, synced=True)
    state = load_state(settings)
    assert state["last_sha"] == second
    assert state["synced_sha"] == second
    assert state["synced_at"]
    assert state["openapi"] == SPEC_V1

    third = commit(repo, {"docs/NOTES.md": "notes"}, "docs")
    report2 = detector.detect(fetch=False)
    acknowledge_changes(settings, report2)
    state2 = load_state(settings)
    assert state2["last_sha"] == third
    assert state2["reviewed_at"]
    assert state2["synced_sha"] == second
    assert state2["openapi"] == SPEC_V1


def test_fetch_detects_remote_branch_commit(tmp_path: Path) -> None:
    repo = init_repo(tmp_path)
    first = commit(repo, {"backend/app/a.py": "v1"}, "init")
    branch = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    remote = tmp_path / "origin.git"
    run_git(tmp_path, "init", "--bare", "-q", str(remote))
    run_git(repo, "remote", "add", "origin", str(remote))
    run_git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    other = tmp_path / "other"
    run_git(tmp_path, "clone", "-q", str(remote), str(other))
    run_git(other, "config", "user.name", "QA Tests")
    run_git(other, "config", "user.email", "qa@example.com")
    second = commit(other, {"backend/app/a.py": "v2"}, "feat: remote")
    run_git(other, "push", "-q", "origin", branch)

    settings = make_settings(tmp_path, repo, change_branch=branch)
    report = ChangeDetector(
        settings, openapi_fetcher=lambda: SPEC_V1
    ).detect(fetch=True)

    assert report.head_ref == f"origin/{branch}"
    assert report.head_sha == second
    assert report.base_sha == first
    assert report.baseline_kind == "previous_commit"
    assert any(change.path == "backend/app/a.py" for change in report.files)


def test_detects_diff_text_and_records_pending_change_for_testchange(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path)
    first = commit(repo, {"backend/app/api/a.py": "v1\n"}, "init")
    second = commit(
        repo,
        {
            "backend/app/api/a.py": "v2\nextra = True\n",
            "frontend/src/App.jsx": "render v2",
        },
        "feat: tri",
    )
    settings = make_settings(tmp_path, repo)
    detector = ChangeDetector(settings, openapi_fetcher=lambda: SPEC_V1)

    report = detector.detect(fetch=False)

    assert report.base_sha == first
    assert report.head_sha == second
    assert "diff --git a/backend/app/api/a.py" in report.diff
    assert "+extra = True" in report.diff
    assert report.to_dict(include_diff=True)["diff"] == report.diff

    record_baseline(settings, report, synced=True)
    state = load_state(settings)
    pending = state["pending_change"]
    assert pending["base_sha"] == first
    assert pending["head_sha"] == second
    assert pending["api"] is True
    assert pending["ui"] is True
    assert pending["zones"] == ["api", "ui"]

    assert clear_pending_change(settings, head_sha=second) is True
    assert "pending_change" not in load_state(settings)
    assert clear_pending_change(settings, head_sha=second) is False


def test_acknowledge_changes_clears_pending_change(tmp_path: Path) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"backend/app/api/a.py": "v1"}, "init")
    second = commit(repo, {"backend/app/api/a.py": "v2"}, "feat")
    settings = make_settings(tmp_path, repo)
    detector = ChangeDetector(settings, openapi_fetcher=lambda: SPEC_V1)

    report = detector.detect(fetch=False)
    record_baseline(settings, report, synced=True)
    assert "pending_change" in load_state(settings)

    third = commit(repo, {"docs/NOTES.md": "notes"}, "docs")
    report2 = detector.detect(fetch=False)
    acknowledge_changes(settings, report2)
    state = load_state(settings)
    assert state["last_sha"] == third
    assert state["synced_sha"] == second
    assert "pending_change" not in state


def test_docs_only_pending_change_sets_no_api_or_ui_flag(tmp_path: Path) -> None:
    repo = init_repo(tmp_path)
    commit(repo, {"docs/README.md": "v1"}, "init")
    commit(repo, {"docs/README.md": "v2"}, "docs")
    settings = make_settings(tmp_path, repo)

    report = ChangeDetector(
        settings, openapi_fetcher=lambda: SPEC_V1
    ).detect(fetch=False)
    record_baseline(settings, report, synced=True)

    pending = load_state(settings)["pending_change"]
    assert pending["api"] is False
    assert pending["ui"] is False
