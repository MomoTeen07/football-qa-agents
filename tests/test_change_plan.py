from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.orchestrator.change_plan import (
    RECOMMENDATION_NO_CHANGES,
    RECOMMENDATION_NONE,
    RECOMMENDATION_SYNC,
    build_change_plan,
    render_change_plan,
)
from app.tools.change_detector import (
    ChangeReport,
    FileChange,
    OpenApiChanges,
)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "workspace_dir": tmp_path / "workspace",
        "real_agents_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def make_report(
    *,
    files: list[FileChange] | None = None,
    openapi: OpenApiChanges | None = None,
) -> ChangeReport:
    return ChangeReport(
        repo_dir="C:/Football",
        head_ref="origin/main",
        head_sha="b" * 40,
        base_sha="a" * 40,
        baseline_kind="recorded",
        commits=["bbb feat: favoris"],
        files=files or [],
        openapi=openapi or OpenApiChanges(compared=True),
    )


def test_api_and_ui_changes_propose_integration_and_e2e_tasks(
    tmp_path: Path,
) -> None:
    report = make_report(
        files=[
            FileChange("M", "backend/app/api/favorites.py", "api"),
            FileChange("M", "frontend/src/App.jsx", "ui"),
        ],
        openapi=OpenApiChanges(
            compared=True, added=["POST /api/favorites"]
        ),
    )
    settings = make_settings(tmp_path, real_agents_enabled=False)

    plan = build_change_plan(report, settings)

    assert [task.agent for task in plan.proposed_tasks] == [
        "api_tester",
        "api_automation",
        "test_designer",
        "ui_automation",
        "test_designer",
    ]
    keys = [task.key for task in plan.proposed_tasks]
    assert len(keys) == len(set(keys))
    assert "impact API/back-end" in plan.summary
    assert "impact UI/front-end" in plan.summary
    assert plan.recommendation == RECOMMENDATION_SYNC
    assert any("OpenAPI ajoutée : POST /api/favorites" in item for item in plan.signals)
    assert plan.llm_used is False
    assert plan.llm_analysis is None


def test_openapi_only_change_triggers_api_tasks(tmp_path: Path) -> None:
    report = make_report(
        openapi=OpenApiChanges(compared=True, changed=["GET /api/football/leagues"])
    )
    plan = build_change_plan(report, make_settings(tmp_path))

    agents = [task.agent for task in plan.proposed_tasks]
    assert "api_tester" in agents
    assert "api_automation" in agents
    assert "ui_automation" not in agents
    assert "OpenAPI" in plan.summary


def test_documentation_only_change_proposes_no_functional_tests(
    tmp_path: Path,
) -> None:
    report = make_report(
        files=[FileChange("M", "docs/REPORT.md", "docs")],
        openapi=OpenApiChanges(compared=True),
    )
    plan = build_change_plan(report, make_settings(tmp_path))

    assert plan.proposed_tasks == []
    assert "aucun test fonctionnel" in plan.summary
    assert plan.recommendation == RECOMMENDATION_NONE
    assert plan.llm_used is False


def test_no_change_plan_is_empty(tmp_path: Path) -> None:
    report = make_report(openapi=OpenApiChanges(compared=True))
    plan = build_change_plan(report, make_settings(tmp_path))

    assert plan.proposed_tasks == []
    assert plan.summary == "Aucun changement détecté depuis la référence."
    assert plan.recommendation == RECOMMENDATION_NO_CHANGES


def test_plan_stays_deterministic_with_real_agents_enabled(
    tmp_path: Path,
) -> None:
    report = make_report(
        files=[FileChange("M", "backend/app/api/favorites.py", "api")],
        openapi=OpenApiChanges(compared=True, added=["POST /api/favorites"]),
    )
    settings = make_settings(tmp_path, real_agents_enabled=True)

    plan = build_change_plan(report, settings)

    assert plan.llm_used is False
    assert plan.llm_analysis is None
    assert plan.warnings == []
    assert [task.agent for task in plan.proposed_tasks][:2] == [
        "api_tester",
        "api_automation",
    ]


def test_render_change_plan_mentions_validation_and_tasks(
    tmp_path: Path,
) -> None:
    report = make_report(
        files=[FileChange("M", "backend/app/api/favorites.py", "api")],
        openapi=OpenApiChanges(compared=True, added=["POST /api/favorites"]),
    )
    report.warnings.append("Exemple d'avertissement")
    plan = build_change_plan(report, make_settings(tmp_path))

    rendered = render_change_plan(report, plan)

    assert "# Détecteur de changements" in rendered
    assert "Recommandation :" in rendered
    assert "Synchronisation de la stack de test recommandée" in rendered
    assert "Aucun test n'a été exécuté" in rendered
    assert "--record" in rendered
    assert "api_tester" in rendered
    assert "POST /api/favorites" in rendered
    assert "backend/app/api/favorites.py" in rendered
    assert "Exemple d'avertissement" in rendered
