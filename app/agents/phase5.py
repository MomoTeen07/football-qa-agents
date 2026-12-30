"""Agents 1 à 3 de la phase 5.

- QA Analyst : analyse déterministe (sans LLM).
- Test Designer : conception déterministe (sans LLM).
- API Tester : analyse OpenAPI réelle, collection Postman et sondes API réelles.

Aucun agent ne déclare d'anomalie sans preuve d'exécution reproductible.
"""

from __future__ import annotations

import logging

from app.agents.base import BaseAgent
from app.config import Settings, get_settings
from app.domain.models import AgentResult, Mission, Task
from app.tools.api_probe import ApiProbe, UnsafeTargetError, ensure_test_api_url
from app.tools.openapi_postman import (
    analyze_openapi,
    build_postman_collection,
    build_postman_environment,
    fetch_openapi,
    write_postman_assets,
)
from app.tools.workspace import write_mission_json

logger = logging.getLogger(__name__)


class QAAnalystAgent(BaseAgent):
    name = "qa_analyst"
    label = "QA Analyst"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def run(self, task: Task, mission: Mission, context: dict | None = None) -> AgentResult:
        baseline = (
            "Stratégie de test proposée : analyser les parcours d'authentification, "
            "de consultation des championnats, de classement, de détail d'équipe et "
            "de gestion des favoris. Risques principaux : isolation des favoris entre "
            "utilisateurs, expiration JWT, cohérence des données football, états "
            "d'erreur de l'interface. Aucun test réel n'a été exécuté."
        )
        return AgentResult(
            agent=self.name,
            summary=baseline,
            artifacts=["plan de test (déterministe)"],
        )


class TestDesignerAgent(BaseAgent):
    name = "test_designer"
    label = "Test Designer"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def run(self, task: Task, mission: Mission, context: dict | None = None) -> AgentResult:
        baseline = (
            "Cas de test proposés selon les techniques ISTQB : partitionnement "
            "d'équivalence sur les champs email/mot de passe, valeurs limites sur "
            "les identifiants, transitions d'état pour la session, tests négatifs "
            "sur les favoris en double et les accès non authentifiés. "
            "Traçabilité prévue : exigence → cas de test → exécution → anomalie."
        )
        return AgentResult(
            agent=self.name,
            summary=baseline,
            artifacts=["matrice de traçabilité (déterministe)"],
        )


class APITesterAgent(BaseAgent):
    name = "api_tester"
    label = "API Tester"

    def __init__(
        self,
        settings: Settings | None = None,
        probe: ApiProbe | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.probe = probe or ApiProbe(self.settings)

    def run(self, task: Task, mission: Mission, context: dict | None = None) -> AgentResult:
        baseline = (
            "Collection Postman à produire : santé, leagues, standings, matches, "
            "team, register, login, users/me, favorites (GET/POST/DELETE). "
            "Vérifications : méthodes HTTP, codes 200/201/204/400/401/404/409/422, "
            "JWT Bearer, isolation entre utilisateurs, schémas JSON. "
            "Aucune requête n'a encore été exécutée."
        )
        if not self.settings.real_agents_enabled:
            return AgentResult(
                agent=self.name,
                summary=baseline,
                artifacts=["postman/collections/football-qa.json (déterministe)"],
            )

        try:
            ensure_test_api_url(self.settings.test_api_url)
        except UnsafeTargetError as exc:
            return AgentResult(
                agent=self.name,
                summary=f"Analyse API non exécutée : {exc}",
                artifacts=[],
            )

        try:
            spec = fetch_openapi(
                self.settings.test_api_url,
                timeout=self.settings.api_probe_timeout_seconds,
            )
        except Exception as exc:
            return AgentResult(
                agent=self.name,
                summary=(
                    "Analyse OpenAPI impossible : "
                    f"{type(exc).__name__}. Aucun test réel exécuté, aucune "
                    "anomalie déclarée."
                ),
                artifacts=[],
            )

        openapi_path = write_mission_json(
            self.settings,
            mission.id,
            "api/openapi.json",
            spec,
        )
        analysis = analyze_openapi(spec)
        analysis_path = write_mission_json(
            self.settings,
            mission.id,
            "api/openapi-analysis.json",
            analysis,
        )

        collection = build_postman_collection(
            spec, self.settings.test_api_url.rstrip("/")
        )
        environment = build_postman_environment(
            self.settings.test_api_url.rstrip("/"),
            test_user_email=self.settings.test_user1_email,
            test_user_password=self.settings.test_user1_password,
        )
        collection_path, environment_path = write_postman_assets(
            self.settings, collection, environment
        )

        try:
            outcome = self.probe.run(mission.id)
        except UnsafeTargetError as exc:
            return AgentResult(
                agent=self.name,
                summary=f"Sondes API non exécutées : {exc}",
                artifacts=[str(collection_path), str(environment_path)],
                evidence=[str(openapi_path), str(analysis_path)],
            )
        except Exception as exc:
            logger.warning(
                "Sondes API indisponibles (%s).", type(exc).__name__
            )
            return AgentResult(
                agent=self.name,
                summary=(
                    "Sondes API non exécutées : "
                    f"{type(exc).__name__}. Aucune anomalie déclarée."
                ),
                artifacts=[str(collection_path), str(environment_path)],
                evidence=[str(openapi_path), str(analysis_path)],
            )

        summary_lines = [
            f"Analyse OpenAPI réelle : {analysis['operation_count']} opérations, "
            f"{len(analysis['schemas'])} schémas.",
            f"Collection Postman générée : {collection_path}",
            f"Environnement Postman : {environment_path}",
            outcome.summary,
        ]
        if outcome.anomalies:
            summary_lines.append(
                "Anomalies reproductibles : "
                + ", ".join(
                    f"{item['method']} {item['path']}"
                    for item in outcome.anomalies
                )
            )

        evidence = [
            str(openapi_path),
            str(analysis_path),
            str(collection_path),
            str(environment_path),
            *outcome.evidence_paths,
        ]

        return AgentResult(
            agent=self.name,
            summary="\n".join(summary_lines),
            artifacts=[str(collection_path), str(environment_path)],
            evidence=evidence,
        )
