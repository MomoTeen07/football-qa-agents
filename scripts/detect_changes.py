"""Détecte les changements du dépôt cible et propose un plan de tests (POC).

Commande explicite : aucune mission n'est créée ni exécutée. Par défaut, la
référence (SHA + snapshot OpenAPI) n'est pas modifiée ; `--record` l'enregistre
après validation du plan.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings
from app.orchestrator.change_plan import build_change_plan, render_change_plan
from app.security import known_secrets, redact_structure
from app.tools.change_detector import (
    ChangeDetectionError,
    ChangeDetector,
    record_baseline,
)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Détecter les changements depuis le dernier SHA enregistré et "
            "proposer un plan de tests, sans l'exécuter."
        )
    )
    parser.add_argument("--repo", default=None, help="dépôt Git cible")
    parser.add_argument("--remote", default=None, help="remote Git (défaut: origin)")
    parser.add_argument("--branch", default=None, help="branche (défaut: main)")
    parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="ne pas interroger le remote : comparaison locale uniquement",
    )
    parser.add_argument(
        "--record",
        action="store_true",
        help="enregistrer le SHA courant et le snapshot OpenAPI après validation",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="sortie JSON (sans le snapshot OpenAPI complet)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = _parse_args(argv)
    settings = get_settings()
    detector = ChangeDetector(
        settings,
        repo_dir=args.repo,
        remote=args.remote,
        branch=args.branch,
    )
    try:
        report = detector.detect(fetch=not args.no_fetch)
    except (ChangeDetectionError, ValueError) as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return 1

    plan = build_change_plan(report, settings)
    if args.json:
        payload = {"report": report.to_dict(), "plan": plan.to_dict()}
        payload = redact_structure(payload, known_secrets(settings))
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(render_change_plan(report, plan))

    if args.record:
        path = record_baseline(settings, report)
        print(f"Référence enregistrée dans {path} (SHA {report.head_sha}).")
    elif not args.json:
        print("Aucune référence enregistrée : utilisez --record après validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
