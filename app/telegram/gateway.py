from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path
from urllib.parse import urlsplit

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    InputMediaPhoto,
    Update,
)
from telegram.constants import ChatAction
from telegram.error import InvalidToken, RetryAfter
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from app.config import PROJECT_ROOT, Settings, get_settings
from app.domain.models import Mission, MissionStatus
from app.office.capture import OfficeCapturer
from app.office.server import create_server
from app.orchestrator.change_plan import (
    RECOMMENDATION_LABELS,
    RECOMMENDATION_NO_CHANGES,
    ChangePlan,
    build_change_plan,
)
from app.orchestrator.manager import Manager
from app.orchestrator.planner import (
    SCOPE_ALL,
    SCOPE_ANALYST,
    SCOPE_API,
    SCOPE_DESIGN,
    SCOPE_DEVOPS,
    SCOPE_UI,
)
from app.security import ensure_within, known_secrets, validate_mission_id
from app.telegram.auth import DENIED_MESSAGE, is_allowed
from app.tools.change_detector import (
    ChangeDetectionError,
    ChangeDetector,
    ChangeReport,
    acknowledge_changes,
    clear_pending_change,
    load_state,
    record_baseline,
)
from app.tools.stack_sync import SyncResult, sync_test_stack

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 3900
MAX_PREVIEW_DIFF_CHARS = 1200
MAX_DIFF_MESSAGE_CHARS = 3200
MAX_DIFF_LINE_CHARS = 300
MAX_PREVIEW_FILES = 25
RECENT_MISSIONS_LIMIT = 10
SECRET_PLACEHOLDER = "[redacted]"
# Telegram n'affiche « en train d'écrire… » que quelques secondes : on le répète.
TYPING_INTERVAL_SECONDS = 4.0
PROGRESS_INTERVAL_SECONDS = TYPING_INTERVAL_SECONDS
DONE_TASK_STATUSES = frozenset({"completed", "failed", "skipped", "blocked"})

BOT_COMMANDS: tuple[tuple[str, str], ...] = (
    ("start", "Démarrer le bot"),
    ("help", "Afficher l'aide"),
    ("changes", "Voir les changements et synchroniser la stack"),
    ("testchange", "Tester les changements synchronisés"),
    ("testanalyst", "QA Analyst : analyse et stratégie"),
    ("testdesign", "Test Designer : conception des cas"),
    ("testapi", "API Tester + API Automation"),
    ("testui", "UI Automation (Playwright)"),
    ("testall", "Campagne complète API + UI"),
    ("testdevops", "DevOps (approbation requise)"),
    ("testreport", "Afficher le dernier rapport"),
    ("missions", "Lister les missions récentes"),
    ("status", "Statut d'une mission"),
    ("approve", "Approuver puis exécuter une mission"),
    ("stop", "Annuler une mission"),
)

FREE_TEXT_DISABLED_TEXT = (
    "Texte libre désactivé. Utilisez une commande explicite de /help "
    "(ex. /changes, /testchange, /testapi, /testall)."
)

START_TEXT = (
    "Bonjour, je suis le Manager QA local de Football QA.\n\n"
    "Je fonctionne uniquement à la demande : aucun test planifié, aucune "
    "mission automatique.\n\n"
    "Commandes disponibles :\n"
    "/help — afficher l'aide\n"
    "/changes — aperçu des changements (fichiers + diff) et synchronisation\n"
    "/testchange — tester uniquement les changements synchronisés\n"
    "/testapi — tester l'API (sondes + automatisation)\n"
    "/testui — tester l'interface (Playwright)\n"
    "/testall — campagne complète API + UI\n"
    "/testanalyst, /testdesign, /testreport — agents d'analyse et rapport\n"
    "/testdevops — préparation DevOps (approbation requise)\n"
    "/missions, /status <id>, /approve <id>, /stop <id>\n\n"
    "Le texte libre est désactivé : utilisez uniquement les commandes."
)

HELP_TEXT = (
    "Aide — Manager QA local\n\n"
    "Changements :\n"
    "/changes — comparer le dépôt cible au dernier SHA enregistré, afficher "
    "les fichiers et le diff, puis proposer Synchroniser / Ignorer\n"
    "/testchange — tester les changements qui viennent d'être synchronisés\n\n"
    "Tests (exécution directe sur la stack de test isolée) :\n"
    "/testanalyst — QA Analyst : analyse et stratégie\n"
    "/testdesign — Test Designer : conception des cas\n"
    "/testapi — API Tester + API Automation\n"
    "/testui — UI Automation (Playwright)\n"
    "/testall — campagne complète API + UI\n"
    "/testreport [mission_id] — afficher le dernier rapport (ou celui d'une "
    "mission)\n"
    "/testdevops — DevOps : prépare une branche/PR, approbation /approve "
    "obligatoire\n\n"
    "Suivi :\n"
    "/missions — afficher les 10 missions les plus récentes\n"
    "/status <mission_id> — statut, tâches et dernier événement\n"
    "/approve <mission_id> — approuver explicitement puis exécuter\n"
    "/stop <mission_id> — demander l'annulation\n\n"
    "Le texte libre est désactivé. Aucune mission n'est créée sans commande "
    "explicite ; aucun planificateur automatique n'est actif."
)

TEST_SCOPE_COMMANDS = {
    "testanalyst": (
        SCOPE_ANALYST,
        "Analyse QA de l'application (/testanalyst)",
    ),
    "testdesign": (
        SCOPE_DESIGN,
        "Conception des cas de test (/testdesign)",
    ),
    "testapi": (
        SCOPE_API,
        "Test API de l'application (/testapi)",
    ),
    "testui": (
        SCOPE_UI,
        "Test UI de l'application (/testui)",
    ),
    "testdevops": (
        SCOPE_DEVOPS,
        "Préparation DevOps (/testdevops)",
    ),
    "testall": (
        SCOPE_ALL,
        "Campagne complète API et UI (/testall)",
    ),
}

KNOWN_COMMANDS = tuple(command for command, _ in BOT_COMMANDS)


class SecretRedactionFilter(logging.Filter):
    """Masque le jeton Telegram dans tous les messages journalisés.

    httpx journalise l'URL complète des appels Bot API, or cette URL contient
    le jeton. Ce filtre garantit qu'aucun secret n'apparaît dans les logs
    locaux, y compris ceux écrits par les bibliothèques tierces.
    """

    def __init__(self, secret: str) -> None:
        super().__init__()
        self._secret = (secret or "").strip()

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secret:
            return True
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - message non formatable
            return True
        if self._secret in message:
            record.msg = message.replace(self._secret, SECRET_PLACEHOLDER)
            record.args = ()
        return True


def install_secret_redaction(secret: str) -> None:
    """Installe le filtre de rédaction sur le logger racine et ses handlers."""
    log_filter = SecretRedactionFilter(secret)
    root = logging.getLogger()
    for handler in root.handlers:
        handler.addFilter(log_filter)
    root.addFilter(log_filter)


class ManagerProvider:
    """Fournit un seul Manager par processus, avec accès thread-safe."""

    def __init__(self, factory: Callable[[], Manager]) -> None:
        self._factory = factory
        self._manager: Manager | None = None
        self._lock = threading.Lock()

    def get(self) -> Manager:
        with self._lock:
            if self._manager is None:
                self._manager = self._factory()
            return self._manager

    def close(self) -> None:
        with self._lock:
            manager = self._manager
            self._manager = None
        if manager is not None:
            manager.close()


class TelegramGateway:
    """Passerelle Telegram en polling, sans scheduler ni mission automatique."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        manager_factory: Callable[[], Manager] | None = None,
        change_detector_factory: Callable[[], ChangeDetector] | None = None,
        sync_runner: Callable[[], SyncResult] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        factory = manager_factory or (lambda: Manager(self.settings))
        self.managers = ManagerProvider(factory)
        self._change_detector_factory = change_detector_factory or (
            lambda: ChangeDetector(self.settings)
        )
        self._sync_runner = sync_runner or (
            lambda: sync_test_stack(self.settings)
        )
        self._run_lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self._office_server = None

    # ------------------------------------------------------------------
    # Construction de l'application
    # ------------------------------------------------------------------
    def build_application(self) -> Application:
        token = self.settings.telegram_bot_token.strip()
        if not token:
            raise RuntimeError(
                "TELEGRAM_BOT_TOKEN est vide : renseignez-le dans .env avant "
                "de démarrer le bot."
            )

        allowed_user_id = self.settings.telegram_allowed_user_id.strip()
        if not allowed_user_id:
            raise RuntimeError(
                "TELEGRAM_ALLOWED_USER_ID est vide : démarrage refusé pour "
                "éviter un bot sans allowlist."
            )

        application = (
            Application.builder()
            .token(token)
            .post_init(self._post_init)
            .build()
        )

        # Contrôle de l'allowlist avant tout autre handler, pour chaque update.
        application.add_handler(TypeHandler(Update, self._guard), group=-1)

        application.add_handler(CommandHandler("start", self._start))
        application.add_handler(CommandHandler("help", self._help))
        application.add_handler(CommandHandler("changes", self._changes))
        application.add_handler(CommandHandler("testchange", self._testchange))
        application.add_handler(CommandHandler("testanalyst", self._testanalyst))
        application.add_handler(CommandHandler("testdesign", self._testdesign))
        application.add_handler(CommandHandler("testapi", self._testapi))
        application.add_handler(CommandHandler("testui", self._testui))
        application.add_handler(CommandHandler("testdevops", self._testdevops))
        application.add_handler(CommandHandler("testall", self._testall))
        application.add_handler(CommandHandler("testreport", self._testreport))
        application.add_handler(CommandHandler("status", self._status))
        application.add_handler(CommandHandler("missions", self._missions))
        application.add_handler(CommandHandler("approve", self._approve))
        application.add_handler(CommandHandler("stop", self._stop))
        application.add_handler(
            CallbackQueryHandler(
                self._change_callback,
                pattern=r"^change:(sync|ignore|diff):[0-9a-fA-F]{7,40}$",
            )
        )
        application.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self._free_text)
        )
        application.add_handler(
            MessageHandler(filters.COMMAND, self._unknown_command)
        )
        application.add_error_handler(self._on_error)
        return application

    async def _post_init(self, application: Application) -> None:
        """Déclare les commandes pour l'autocomplétion Telegram."""
        commands = [
            BotCommand(command, description)
            for command, description in BOT_COMMANDS
        ]
        try:
            await application.bot.set_my_commands(commands)
        except Exception:
            logger.warning(
                "Enregistrement des commandes Telegram impossible : "
                "l'autocomplétion peut rester absente."
            )

    def run(self) -> None:
        application = self.build_application()
        try:
            application.run_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
            )
        finally:
            self.managers.close()

    # ------------------------------------------------------------------
    # Allowlist
    # ------------------------------------------------------------------
    def _user_is_allowed(self, update: Update) -> bool:
        user = update.effective_user
        return is_allowed(
            user.id if user is not None else None,
            self.settings.telegram_allowed_user_id,
        )

    async def _guard(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if self._user_is_allowed(update):
            return

        # Message neutre : aucune information sur la configuration.
        await self._reply(update, DENIED_MESSAGE)
        raise ApplicationHandlerStop

    # ------------------------------------------------------------------
    # Commandes
    # ------------------------------------------------------------------
    async def _start(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return
        await self._reply(update, START_TEXT)

    async def _help(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return
        await self._reply(update, HELP_TEXT)

    async def _status(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return

        mission_id = _first_argument(context)
        if not mission_id:
            await self._reply(update, "Usage : /status <mission_id>")
            return

        try:
            text = await asyncio.to_thread(self._status_text, mission_id)
        except ValueError:
            await self._reply(update, f"Mission introuvable : {mission_id}")
            return
        await self._reply(update, text)

    async def _missions(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return
        text = await asyncio.to_thread(self._missions_text)
        await self._reply(update, text)

    async def _approve(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return

        mission_id = _first_argument(context)
        if not mission_id:
            await self._reply(update, "Usage : /approve <mission_id>")
            return

        waiting_message = await self._reply(
            update,
            _waiting_text(
                mission_id,
                "approuvée",
                office_url=self.settings.office_url,
            ),
        )
        try:
            mission, duration_s = await self._run_mission_with_feedback(
                update,
                mission_id,
                approved=True,
                message=waiting_message,
            )
        except ValueError:
            await self._reply(update, f"Mission introuvable : {mission_id}")
            return
        await self._reply(
            update,
            _mission_result_text(
                mission,
                "Mission approuvée",
                duration_s=duration_s,
                office_url=self.settings.office_url,
            ),
            parse_mode="HTML",
        )

    async def _stop(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return

        mission_id = _first_argument(context)
        if not mission_id:
            await self._reply(update, "Usage : /stop <mission_id>")
            return

        try:
            manager = await asyncio.to_thread(self.managers.get)
            mission = await asyncio.to_thread(manager.cancel_mission, mission_id)
        except ValueError:
            await self._reply(update, f"Mission introuvable : {mission_id}")
            return

        if mission.status in {
            MissionStatus.COMPLETED,
            MissionStatus.FAILED,
            MissionStatus.CANCELLED,
        }:
            await self._reply(
                update,
                f"Mission {mission.id} déjà terminée : {mission.status.value}.",
            )
            return

        await self._reply(
            update,
            f"Annulation demandée pour la mission {mission.id}.\n"
            f"Statut actuel : {mission.status.value}.",
        )

    async def _free_text(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return

        message = update.effective_message
        text = (message.text or "").strip() if message is not None else ""
        if not text:
            return
        await self._reply(update, FREE_TEXT_DISABLED_TEXT)

    async def _testanalyst(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testanalyst")

    async def _testdesign(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testdesign")

    async def _testapi(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testapi")

    async def _testui(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testui")

    async def _testdevops(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testdevops")

    async def _testall(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await self._run_test_command(update, "testall")

    async def _run_test_command(self, update: Update, command: str) -> None:
        if not self._user_is_allowed(update):
            return
        scope, instruction = TEST_SCOPE_COMMANDS[command]
        try:
            manager = await asyncio.to_thread(self.managers.get)
            mission = await asyncio.to_thread(
                manager.create_mission, instruction, scope=scope
            )
        except Exception:
            await self._reply(
                update, "⚠️ Impossible de créer la mission. Consultez les logs locaux."
            )
            return
        await self._execute_created_mission(update, mission)

    async def _execute_created_mission(
        self, update: Update, mission: Mission
    ) -> None:
        if mission.requires_approval:
            approval = (
                f"Mission {mission.id} créée.\n"
                f"Approbation requise : "
                f"{mission.approval_reason or 'action sensible'}.\n"
                f"La mission n'a pas été exécutée. Utilisez "
                f"/approve {mission.id} pour l'autoriser."
            )
            await self._reply(
                update,
                _with_office_link(
                    approval,
                    mission.id,
                    office_url=self.settings.office_url,
                ),
            )
            return

        waiting_message = await self._reply(
            update,
            _waiting_text(
                mission.id,
                "créée",
                office_url=self.settings.office_url,
            ),
        )
        mission, duration_s = await self._run_mission_with_feedback(
            update,
            mission.id,
            message=waiting_message,
        )
        await self._reply(
            update,
            _mission_result_text(
                mission,
                duration_s=duration_s,
                office_url=self.settings.office_url,
            ),
            parse_mode="HTML",
        )

    async def _testchange(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not self._user_is_allowed(update):
            return
        await self._reply(update, "⏳ Vérification des changements en attente…")
        try:
            report = await asyncio.to_thread(self._detect_report)
        except (ChangeDetectionError, ValueError) as exc:
            await self._reply(update, f"⚠️ Détection impossible : {exc}")
            return
        state = await asyncio.to_thread(load_state, self.settings)
        pending = state.get("pending_change")
        if not isinstance(pending, dict):
            if report.files or report.openapi.has_changes:
                await self._reply(
                    update,
                    "⚠️ Des changements ne sont pas synchronisés. Faites /changes "
                    "puis cliquez sur Synchroniser la stack de test.",
                )
            else:
                await self._reply(
                    update,
                    "Aucun changement en attente de test. Faites /changes après "
                    "une modification du dépôt.",
                )
            return

        pending_head = pending.get("head_sha")
        synced = state.get("synced_sha")
        if not isinstance(pending_head, str) or synced != pending_head:
            await self._reply(
                update,
                "⚠️ La stack de test n'est pas alignée sur les changements en "
                "attente. Faites /changes puis Synchroniser la stack de test.",
            )
            return
        if report.head_sha != pending_head:
            await self._reply(
                update,
                "⚠️ Les changements ont évolué depuis la synchronisation. "
                "Faites /changes puis Synchroniser la stack de test.",
            )
            return

        api_touched = bool(pending.get("api"))
        ui_touched = bool(pending.get("ui"))
        if not api_touched and not ui_touched:
            await asyncio.to_thread(
                clear_pending_change, self.settings, head_sha=pending_head
            )
            await self._reply(
                update,
                "Changements sans impact API/UI (documentation/configuration) : "
                "aucun test fonctionnel nécessaire.",
            )
            return

        scope = (
            SCOPE_ALL
            if api_touched and ui_touched
            else (SCOPE_API if api_touched else SCOPE_UI)
        )
        labels = []
        if api_touched:
            labels.append("API")
        if ui_touched:
            labels.append("UI")
        base = pending.get("base_sha")
        base_short = base[:10] if isinstance(base, str) and base else "aucune"
        instruction = (
            f"Test des changements {base_short} → {pending_head[:10]} "
            f"({' + '.join(labels)})"
        )
        try:
            manager = await asyncio.to_thread(self.managers.get)
            mission = await asyncio.to_thread(
                manager.create_mission, instruction, scope=scope
            )
        except Exception:
            await self._reply(
                update, "⚠️ Impossible de créer la mission. Consultez les logs locaux."
            )
            return
        if mission.requires_approval:
            await self._execute_created_mission(update, mission)
            return

        waiting_message = await self._reply(
            update,
            _waiting_text(
                mission.id, "créée", office_url=self.settings.office_url
            ),
        )
        mission, duration_s = await self._run_mission_with_feedback(
            update, mission.id, message=waiting_message
        )
        cleared = False
        if mission.status == MissionStatus.COMPLETED:
            cleared = await asyncio.to_thread(
                clear_pending_change, self.settings, head_sha=pending_head
            )
        result_text = _mission_result_text(
            mission,
            duration_s=duration_s,
            office_url=self.settings.office_url,
        )
        if cleared:
            result_text += "\n✅ Changements marqués comme testés."
        await self._reply(update, result_text, parse_mode="HTML")

    async def _testreport(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if not self._user_is_allowed(update):
            return
        mission_id = _first_argument(context)
        try:
            text = await asyncio.to_thread(self._report_text, mission_id)
        except ValueError as exc:
            await self._reply(update, f"⚠️ {exc}")
            return
        await self._reply(update, text)

    def _report_text(self, mission_id: str) -> str:
        reports_dir = Path(self.settings.reports_dir).resolve()
        if mission_id:
            safe_id = validate_mission_id(mission_id)
            path = ensure_within(reports_dir, reports_dir / f"{safe_id}.md")
        else:
            candidates = (
                sorted(
                    (
                        candidate
                        for candidate in reports_dir.glob("*.md")
                        if candidate.is_file()
                    ),
                    key=lambda candidate: candidate.stat().st_mtime,
                    reverse=True,
                )
                if reports_dir.is_dir()
                else []
            )
            if not candidates:
                raise ValueError("Aucun rapport disponible.")
            path = candidates[0]
        if not path.is_file():
            raise ValueError(f"Rapport introuvable : {mission_id}")
        return path.read_text(encoding="utf-8")

    async def _changes(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return
        await self._send_change_preview(update)

    def _detect_report(self) -> ChangeReport:
        return self._change_detector_factory().detect(fetch=True)

    def _detect_and_plan(self) -> tuple[ChangeReport, ChangePlan]:
        report = self._detect_report()
        return report, build_change_plan(report, self.settings)

    async def _send_change_preview(self, update: Update) -> None:
        started = time.monotonic()
        status_message = await self._reply(
            update, "⏳ Analyse des changements en cours…"
        )
        typing_task = asyncio.create_task(
            self._typing_loop(
                update,
                message=status_message,
                started=started,
                label="Analyse des changements en cours…",
            )
        )
        try:
            try:
                report, plan = await asyncio.to_thread(self._detect_and_plan)
            finally:
                typing_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await typing_task
        except (ChangeDetectionError, ValueError) as exc:
            await self._finish_status_message(
                status_message, "❌ Analyse des changements en échec.", started
            )
            await self._reply(update, f"⚠️ Détection impossible : {exc}")
            return
        await self._finish_status_message(
            status_message,
            "✅ Analyse des changements terminée.",
            started,
        )
        state = await asyncio.to_thread(load_state, self.settings)
        markup = _change_keyboard(report, plan, state)
        await self._reply(
            update,
            _change_preview_text(report, plan, state),
            markup=markup,
            parse_mode="HTML",
        )

    async def _change_callback(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        query = update.callback_query
        if query is None or not self._user_is_allowed(update):
            return
        with contextlib.suppress(Exception):
            await query.answer()
        parts = (getattr(query, "data", "") or "").split(":")
        if len(parts) != 3 or parts[0] != "change" or parts[1] not in {
            "sync",
            "ignore",
            "diff",
        }:
            await self._reply(update, "Action de changement invalide.")
            return
        action, short_sha = parts[1], parts[2]
        try:
            report = await asyncio.to_thread(self._detect_report)
        except (ChangeDetectionError, ValueError) as exc:
            await self._reply(update, f"⚠️ Détection impossible : {exc}")
            return
        if not report.head_sha.lower().startswith(short_sha.lower()):
            await self._reply(
                update,
                "⚠️ Les changements ont évolué depuis cet aperçu. "
                "Relancez /changes.",
            )
            return
        if action == "diff":
            await self._send_full_diff(update, report)
            return
        if action == "ignore":
            await self._ignore_changes(update, report)
            return
        await self._sync_stack(update, report)

    async def _send_full_diff(
        self, update: Update, report: ChangeReport
    ) -> None:
        if not report.diff.strip():
            await self._reply(
                update, "Aucun diff textuel disponible pour ces changements."
            )
            return
        base = report.base_sha[:10] if report.base_sha else "aucune"
        head = report.head_sha[:10]
        sections = _parse_diff_sections(report.diff)
        if not sections:
            text = (
                f"📄 Diff complet ({_esc(base)} → {_esc(head)})\n\n"
                f"<pre>{_esc(report.diff.strip())}</pre>"
            )
            await self._reply(update, text, parse_mode="HTML")
            return
        for section in sections:
            header = (
                f"📄 Diff complet ({_esc(base)} → {_esc(head)})\n\n"
                f"📄 <b>{_esc(section.path)}</b> "
                f"· <b>+{section.added} −{section.removed}</b>\n"
            )
            chunks = _chunk_escaped_lines(
                section.lines,
                MAX_DIFF_MESSAGE_CHARS - len(header) - len("<pre></pre>"),
            )
            for chunk in chunks:
                await self._reply(
                    update,
                    f"{header}<pre>{chunk}</pre>",
                    parse_mode="HTML",
                )

    async def _ignore_changes(
        self, update: Update, report: ChangeReport
    ) -> None:
        try:
            await asyncio.to_thread(acknowledge_changes, self.settings, report)
        except (OSError, ValueError):
            await self._reply(
                update, "⚠️ Impossible d'enregistrer la référence locale."
            )
            return
        state = await asyncio.to_thread(load_state, self.settings)
        await self._reply(
            update,
            "⏭️ Changements marqués comme vus "
            f"(SHA {report.head_sha[:10]}).\n"
            "Aucune synchronisation de la stack de test n'a été effectuée.\n"
            f"{_stack_status_line(state, report)}",
        )

    async def _sync_stack(self, update: Update, report: ChangeReport) -> None:
        async with self._sync_lock:
            started = time.monotonic()
            status_message = await self._reply(
                update,
                "⏳ Synchronisation de la stack de test en cours…\n"
                "Reconstruction Docker (--build) puis redémarrage : cela peut "
                "prendre plusieurs minutes.",
            )
            typing_task = asyncio.create_task(
                self._typing_loop(
                    update,
                    message=status_message,
                    started=started,
                    label="Synchronisation de la stack de test en cours…",
                )
            )
            try:
                result = await asyncio.to_thread(self._sync_runner)
            finally:
                typing_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await typing_task
            if not result.ok:
                await self._finish_status_message(
                    status_message,
                    "❌ Synchronisation de la stack de test en échec.",
                    started,
                )
                await self._reply(
                    update,
                    "❌ Échec de la synchronisation de la stack de test.\n"
                    f"Détail : {result.detail}\n"
                    "Référence non enregistrée : la stack reste sur son état "
                    "précédent.",
                )
                return
            await self._finish_status_message(
                status_message,
                "✅ Synchronisation de la stack de test terminée.",
                started,
            )
            try:
                fresh = await asyncio.to_thread(self._detect_report)
                await asyncio.to_thread(
                    record_baseline,
                    self.settings,
                    fresh,
                    synced=True,
                )
            except (ChangeDetectionError, ValueError, OSError) as exc:
                await self._reply(
                    update,
                    "✅ Stack de test synchronisée "
                    f"({result.duration_s:.0f} s), mais la référence n'a pas "
                    f"pu être enregistrée ({type(exc).__name__}). "
                    "Relancez /changes.",
                )
                return
            await self._reply(
                update,
                "✅ Stack de test synchronisée et démarrée "
                f"({result.duration_s:.0f} s).\n"
                f"Référence enregistrée : SHA {fresh.head_sha[:10]} + "
                "snapshot OpenAPI.\n"
                "Utilisez /testchange pour tester les changements, ou une "
                "commande /test… ciblée, ou /changes.",
            )

    async def _unknown_command(
        self,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        if not self._user_is_allowed(update):
            return
        message = update.effective_message
        raw = (message.text or "").strip() if message is not None else ""
        command = ""
        if raw:
            command = raw.split()[0].lstrip("/").split("@", 1)[0].lower()
        matches = (
            get_close_matches(command, KNOWN_COMMANDS, n=1, cutoff=0.6)
            if command
            else []
        )
        if matches:
            await self._reply(
                update,
                f"Commande inconnue : /{command}\n"
                f"Vouliez-vous dire /{matches[0]} ?\n"
                "Utilisez /help pour afficher les commandes.",
            )
            return
        await self._reply(
            update,
            "Commande inconnue. Utilisez /help pour afficher les commandes.",
        )

    # ------------------------------------------------------------------
    # Exécution synchrone déportée dans un thread
    # ------------------------------------------------------------------
    async def _run_mission_with_feedback(
        self,
        update: Update,
        mission_id: str,
        *,
        approved: bool = False,
        message: object | None = None,
    ) -> tuple[Mission, float]:
        """Exécute la mission en gardant l'utilisateur informé de l'attente.

        Le message d'attente est édité avec le temps écoulé et l'avancement
        par étapes ; l'indicateur « en train d'écrire » est renvoyé
        périodiquement tant que le Manager travaille, puis arrêté. La durée
        réelle est retournée pour être affichée dans la réponse finale.
        """
        started = time.monotonic()
        typing_task = asyncio.create_task(
            self._typing_loop(
                update,
                mission_id=mission_id,
                message=message,
                started=started,
            )
        )
        image_task = asyncio.create_task(
            self._live_image_loop(update, mission_id, started)
        )
        try:
            mission = await self._run_mission(mission_id, approved=approved)
        finally:
            for task in (typing_task, image_task):
                task.cancel()
            for task in (typing_task, image_task):
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        elapsed = time.monotonic() - started
        await self._finish_status_message(
            message,
            f"✅ Mission {mission_id} terminée ({mission.status.value}).",
            started,
        )
        return mission, elapsed

    async def _typing_loop(
        self,
        update: Update,
        *,
        mission_id: str | None = None,
        message: object | None = None,
        started: float | None = None,
        label: str = "Exécution en cours…",
    ) -> None:
        """Maintient l'activité Telegram et édite l'avancement de l'attente."""
        get_bot = getattr(update, "get_bot", None)
        bot = get_bot() if callable(get_bot) else None
        chat_id = getattr(update.effective_message, "chat_id", None)
        if bot is None or chat_id is None:
            return
        start = started if started is not None else time.monotonic()

        while True:
            try:
                await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                if message is not None and hasattr(message, "edit_text"):
                    progress = (
                        await self._mission_progress(mission_id)
                        if mission_id
                        else None
                    )
                    await message.edit_text(
                        _progress_text(
                            mission_id,
                            time.monotonic() - start,
                            progress,
                            label=label,
                            office_url=self.settings.office_url,
                        )
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                # Un échec d'indicateur ne doit jamais interrompre la mission.
                logger.debug("Indicateur d'activité Telegram indisponible.")
                return
            await asyncio.sleep(PROGRESS_INTERVAL_SECONDS)

    async def _mission_progress(
        self, mission_id: str
    ) -> tuple[int, int, str | None] | None:
        """Lit l'avancement des tâches sans jamais bloquer la mission."""
        try:
            return await asyncio.to_thread(self._read_mission_progress, mission_id)
        except Exception:
            return None

    def _read_mission_progress(
        self, mission_id: str
    ) -> tuple[int, int, str | None] | None:
        manager = self.managers.get()
        status = getattr(manager, "status", None)
        if not callable(status):
            return None
        data = status(mission_id)
        tasks = data.get("tasks") or []
        total = len(tasks)
        if total == 0:
            return (0, 0, None)
        done = 0
        running_agent: str | None = None
        for task in tasks:
            value = getattr(task, "status", "")
            value = getattr(value, "value", value)
            if value in DONE_TASK_STATUSES:
                done += 1
            elif value == "running" and running_agent is None:
                running_agent = getattr(task, "agent", None)
        return (done, total, running_agent)

    def _ensure_office_server(self, manager: Manager) -> None:
        """Démarre le bureau local si aucun serveur n'écoute déjà."""
        if self._office_server is not None:
            return
        parsed = urlsplit(self.settings.office_url or "http://127.0.0.1:5180")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 5180
        try:
            server = create_server(
                manager.store,
                host=host,
                port=port,
                static_dir=PROJECT_ROOT / "office",
                allure_root=self.settings.allure_results_dir,
                reports_dir=self.settings.reports_dir,
                secrets=known_secrets(self.settings),
            )
        except OSError:
            # Un serveur du bureau écoute déjà (lancé par run_office.py).
            return
        thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
            name="office-http",
        )
        thread.start()
        self._office_server = server

    async def _live_image_loop(
        self,
        update: Update,
        mission_id: str,
        started: float,
    ) -> None:
        """Envoie puis rafraîchit une capture du bureau pendant la mission."""
        if not self.settings.office_live_image:
            return
        get_bot = getattr(update, "get_bot", None)
        bot = get_bot() if callable(get_bot) else None
        chat_id = getattr(update.effective_message, "chat_id", None)
        if bot is None or chat_id is None:
            return
        if not hasattr(bot, "send_photo") or not hasattr(
            bot, "edit_message_media"
        ):
            return
        try:
            manager = await asyncio.to_thread(self.managers.get)
            await asyncio.to_thread(self._ensure_office_server, manager)
        except Exception:
            logger.debug("Serveur du bureau virtuel indisponible.")
            return

        base_url = (self.settings.office_url or "").strip().rstrip("/")
        if not base_url:
            return
        url = f"{base_url}/?mission_id={mission_id}"
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="office-shot")
        capturer = OfficeCapturer(url)
        photo_message = None
        interval = max(0.5, float(self.settings.office_image_interval_seconds))
        try:
            await loop.run_in_executor(executor, capturer.start)
            while True:
                try:
                    photo = await loop.run_in_executor(executor, capturer.capture)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.debug("Capture du bureau virtuel indisponible.")
                    return
                progress = await self._mission_progress(mission_id)
                caption = _progress_text(
                    mission_id,
                    time.monotonic() - started,
                    progress,
                    office_url=self.settings.office_url,
                )
                try:
                    media = InputFile(photo, filename="office.jpg")
                    if photo_message is None:
                        photo_message = await bot.send_photo(
                            chat_id=chat_id,
                            photo=media,
                            caption=caption,
                        )
                    else:
                        await bot.edit_message_media(
                            chat_id=chat_id,
                            message_id=photo_message.message_id,
                            media=InputMediaPhoto(media=media, caption=caption),
                        )
                except RetryAfter as exc:
                    await asyncio.sleep(float(exc.retry_after))
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.debug("Photo du bureau virtuel indisponible.")
                    return
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Bureau virtuel en direct indisponible.")
        finally:
            with contextlib.suppress(Exception):
                await loop.run_in_executor(executor, capturer.close)
            executor.shutdown(wait=False)

    async def _finish_status_message(
        self,
        message: object | None,
        text: str,
        started: float,
    ) -> None:
        if message is None or not hasattr(message, "edit_text"):
            return
        elapsed = _format_elapsed(time.monotonic() - started)
        with contextlib.suppress(Exception):
            await message.edit_text(f"{text} · {elapsed}")

    async def _run_mission(
        self,
        mission_id: str,
        *,
        approved: bool = False,
    ) -> Mission:
        """Exécute une mission hors de la boucle asyncio.

        Le Manager est synchrone. Le verrou empêche deux exécutions
        simultanées dans le même processus.
        """
        async with self._run_lock:
            manager = await asyncio.to_thread(self.managers.get)
            return await asyncio.to_thread(
                manager.run_mission,
                mission_id,
                approved=approved,
            )

    def _status_text(self, mission_id: str) -> str:
        manager = self.managers.get()
        data = manager.status(mission_id)
        mission: Mission = data["mission"]

        lines = [
            f"Mission {mission.id}",
            f"Statut : {mission.status.value}",
            f"Instruction : {mission.instruction}",
        ]
        if mission.requires_approval:
            lines.append(
                f"Approbation : {mission.approval_reason or 'requise'}"
            )
        if mission.report_path:
            lines.append(f"Rapport : {mission.report_path}")

        tasks = data["tasks"]
        lines.append("Tâches :")
        if tasks:
            for task in tasks[:20]:
                lines.append(f"- {task.agent} [{task.status.value}] {task.title}")
            if len(tasks) > 20:
                lines.append(f"- … et {len(tasks) - 20} autre(s)")
        else:
            lines.append("- aucune")

        events = data["events"]
        if events:
            lines.append(f"Dernier événement : {events[-1].type}")
        else:
            lines.append("Dernier événement : aucun")

        return "\n".join(lines)

    def _missions_text(self) -> str:
        missions = self.managers.get().list_missions()[:RECENT_MISSIONS_LIMIT]
        if not missions:
            return "Aucune mission enregistrée."

        lines = ["Missions récentes :"]
        for mission in missions:
            lines.append(
                f"- {mission.id} [{mission.status.value}] "
                f"{mission.instruction[:80]}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Réponses et erreurs
    # ------------------------------------------------------------------
    async def _reply(
        self,
        update: Update,
        text: str,
        *,
        markup: InlineKeyboardMarkup | None = None,
        parse_mode: str | None = None,
    ) -> object | None:
        message = update.effective_message
        if message is None:
            return None

        if parse_mode == "HTML":
            chunks = _split_html_chunks(text, MAX_MESSAGE_LENGTH)
        else:
            chunks = [
                text[start : start + MAX_MESSAGE_LENGTH]
                for start in range(0, max(len(text), 1), MAX_MESSAGE_LENGTH)
            ]
        first_message: object | None = None
        first = True
        for chunk in chunks:
            kwargs: dict[str, object] = {}
            if first and markup is not None:
                kwargs["reply_markup"] = markup
            if parse_mode:
                kwargs["parse_mode"] = parse_mode
            try:
                sent = await message.reply_text(chunk, **kwargs)
            except Exception:
                # Aucun détail technique ni secret n'est journalisé.
                logger.warning("Échec de l'envoi d'une réponse Telegram.")
                return first_message
            if first:
                first_message = sent
            first = False
        return first_message

    async def _on_error(
        self,
        update: object,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        error = getattr(context, "error", None)
        logger.error(
            "Erreur interne Telegram : %s",
            type(error).__name__ if error is not None else "inconnue",
        )
        if isinstance(update, Update):
            await self._reply(
                update,
                "Une erreur interne est survenue. Consultez les logs locaux.",
            )


def _first_argument(context: ContextTypes.DEFAULT_TYPE | None) -> str:
    if context is None or not getattr(context, "args", None):
        return ""
    return context.args[0].strip()


def _office_link(office_url: str, mission_id: str) -> str:
    """Lien local du bureau virtuel pour une mission donnée."""
    base = (office_url or "").strip().rstrip("/")
    if not base:
        return ""
    return f"{base}/?mission_id={mission_id}"


def _with_office_link(text: str, mission_id: str, *, office_url: str) -> str:
    link = _office_link(office_url, mission_id)
    if not link:
        return text
    return f"{text}\n🖥️ Bureau virtuel : {link}"


def _waiting_text(
    mission_id: str,
    state: str,
    *,
    office_url: str = "",
) -> str:
    """Message d'attente envoyé immédiatement, avant l'exécution."""
    text = (
        f"Mission {mission_id} {state}.\n"
        "⏳ Exécution en cours… le résultat sera envoyé ici dès la fin.\n"
        "Vous n'avez rien à renvoyer : l'indicateur d'activité reste affiché "
        "pendant tout le traitement."
    )
    return _with_office_link(text, mission_id, office_url=office_url)


def _office_report_link(office_url: str, mission_id: str) -> str:
    base = (office_url or "").strip().rstrip("/")
    if not base:
        return ""
    return f"{base}/report/{mission_id}"


def _mission_result_text(
    mission: Mission,
    title: str | None = None,
    *,
    duration_s: float | None = None,
    office_url: str = "",
) -> str:
    lines = [
        f"<b>{_esc(title or 'Mission exécutée')}</b>",
        f"ID : <code>{_esc(mission.id)}</code>",
        f"Statut : {_esc(mission.status.value)}",
    ]
    if duration_s is not None:
        lines.append(f"Durée : {duration_s:.0f} s")
    if mission.report_path:
        lines.append(f"Rapport : <code>{_esc(mission.report_path)}</code>")
        report_link = _office_report_link(office_url, mission.id)
        if report_link:
            lines.append(
                f'📄 <a href="{html.escape(report_link, quote=True)}">'
                "Ouvrir le rapport</a>"
            )
    return "\n".join(lines)


@dataclass
class _DiffSection:
    path: str
    added: int = 0
    removed: int = 0
    lines: list[str] = field(default_factory=list)


def _esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _progress_text(
    mission_id: str | None,
    elapsed: float,
    progress: tuple[int, int, str | None] | None,
    *,
    label: str = "Exécution en cours…",
    office_url: str = "",
) -> str:
    elapsed_text = _format_elapsed(elapsed)
    if mission_id:
        if progress is not None and progress[1] > 0:
            done, total, agent = progress
            percent = min(99, int(done * 100 / total))
            lines = [
                f"⏳ Mission {mission_id} — étape {done}/{total} ({percent} %)",
                f"Temps écoulé : {elapsed_text}",
            ]
            if agent:
                lines.append(f"Agent en cours : {agent}")
        else:
            lines = [
                f"⏳ Mission {mission_id} — préparation du plan…",
                f"Temps écoulé : {elapsed_text}",
            ]
        link = _office_link(office_url, mission_id)
        if link:
            lines.append(f"🖥️ Bureau virtuel : {link}")
        return "\n".join(lines)
    return f"⏳ {label}\nTemps écoulé : {elapsed_text}"


def _diff_path_from_header(header: str) -> str:
    match = re.search(r" b/(.+)$", header)
    if match:
        return match.group(1).strip('"')
    parts = header.split()
    return parts[-1].removeprefix("b/") if parts else "fichier"


def _truncate_diff_line(line: str, limit: int = MAX_DIFF_LINE_CHARS) -> str:
    if len(line) <= limit:
        return line
    return line[:limit].rstrip() + " …"


def _compact_hunk_header(line: str) -> str:
    match = re.match(r"^(@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@)", line)
    return match.group(1) if match else _truncate_diff_line(line, 80)


def _parse_diff_sections(diff: str) -> list[_DiffSection]:
    sections: list[_DiffSection] = []
    current: _DiffSection | None = None
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            current = _DiffSection(path=_diff_path_from_header(raw))
            sections.append(current)
            continue
        if current is None:
            continue
        if raw.startswith("@@ "):
            current.lines.append(_compact_hunk_header(raw))
        elif raw.startswith("+") and not raw.startswith("+++"):
            current.added += 1
            current.lines.append(_truncate_diff_line(raw))
        elif raw.startswith("-") and not raw.startswith("---"):
            current.removed += 1
            current.lines.append(_truncate_diff_line(raw))
        elif raw.startswith(" "):
            current.lines.append(_truncate_diff_line(raw))
        # En-têtes Git (index, ---, +++, modes, renommages) ignorés.
    return sections


def _chunk_escaped_lines(lines: list[str], budget: int) -> list[str]:
    safe_budget = max(200, budget)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for raw in lines:
        line = _esc(raw)
        if len(line) > safe_budget:
            line = line[:safe_budget]
        extra = 1 if current else 0
        if current and current_len + extra + len(line) > safe_budget:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += extra + len(line)
    if current:
        chunks.append("\n".join(current))
    return chunks or [""]


def _render_diff_preview(
    diff: str, limit: int = MAX_PREVIEW_DIFF_CHARS
) -> str:
    sections = _parse_diff_sections(diff)
    if not sections:
        raw = _esc(diff.strip())
        if len(raw) > limit:
            raw = raw[:limit].rstrip() + "\n…"
        return f"<pre>{raw}</pre>"
    blocks: list[str] = []
    budget = limit
    for section in sections:
        if budget <= 0:
            break
        lines: list[str] = []
        for raw_line in section.lines:
            escaped_line = _esc(raw_line)
            cost = len(escaped_line) + 1
            if cost > budget:
                lines.append("…")
                budget = 0
                break
            lines.append(raw_line)
            budget -= cost
        header = (
            f"📄 {section.path} "
            f"(+{section.added} −{section.removed})"
        )
        body = "\n".join(_esc(line) for line in lines)
        blocks.append(f"{_esc(header)}\n<pre>{body}</pre>")
    return "\n".join(blocks) if blocks else "<pre>…</pre>"


def _split_html_chunks(text: str, limit: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Découpe un texte HTML en respectant l'équilibre des balises <pre>."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    in_pre = False

    def flush() -> None:
        nonlocal current, current_len
        if not current:
            return
        chunk = "\n".join(current)
        if in_pre:
            chunk += "</pre>"
        chunks.append(chunk)
        current = ["<pre>"] if in_pre else []
        current_len = len("<pre>") if in_pre else 0

    for line in text.split("\n"):
        extra = 1 if current else 0
        closing = len("</pre>") if in_pre else 0
        if current and current_len + extra + len(line) + closing > limit:
            flush()
            extra = 1 if current else 0
            closing = len("</pre>") if in_pre else 0
        current.append(line)
        current_len += extra + len(line)
        in_pre = (
            in_pre + line.count("<pre>") - line.count("</pre>")
        ) > 0
    if current:
        chunks.append("\n".join(current))
    return chunks


def _stack_status_line(state: dict, report: ChangeReport) -> str:
    synced = state.get("synced_sha")
    synced_short = synced[:10] if isinstance(synced, str) and synced else "inconnue"
    head_short = report.head_sha[:10]
    if isinstance(synced, str) and synced == report.head_sha:
        return f"Stack de test : {synced_short} (alignée sur la référence)."
    return (
        f"Stack de test : {synced_short} — en retard par rapport à "
        f"{head_short}."
    )


def _clean_analysis_text(text: str, limit: int = 500) -> str:
    """Nettoie le Markdown LLM et l'aère en puces pour Telegram."""
    cleaned = text.replace("```", " ").replace("`", "")
    cleaned = cleaned.replace("**", "").replace("__", "")
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", cleaned)
    cleaned = re.sub(r"\s+[\*\-]\s+(?=\S)", "\n• ", cleaned)
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = " ".join(raw_line.split()).strip()
        if not line:
            continue
        if not line.startswith("• "):
            line = f"• {line}"
        lines.append(line)
    result = "\n".join(lines)
    if len(result) > limit:
        cut = result[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
        result = f"{cut}…"
    return result


def _change_preview_text(
    report: ChangeReport, plan: ChangePlan, state: dict
) -> str:
    base = report.base_sha[:10] if report.base_sha else "aucune"
    recommendation = RECOMMENDATION_LABELS.get(
        plan.recommendation, plan.recommendation
    )
    lines = [
        "🔍 Détecteur de changements — aperçu",
        "",
        f"📌 Référence comparée : {_esc(base)} → {_esc(report.head_sha[:10])}",
        f"🌿 Branche : {_esc(report.head_ref)}",
        f"📦 Commits : {len(report.commits)} · "
        f"Fichiers : {len(report.files)}",
    ]
    if report.commits:
        lines.append("")
        lines.append("📝 Commits :")
        for commit in report.commits[:5]:
            lines.append(f"• {_esc(commit)}")
        if len(report.commits) > 5:
            lines.append(f"• … et {len(report.commits) - 5} autre(s)")
    lines.append("")
    if report.files:
        lines.append(f"📄 Fichiers modifiés ({len(report.files)}) :")
        for change in report.files[:MAX_PREVIEW_FILES]:
            lines.append(
                f"• {_esc(change.status)} [{_esc(change.zone)}] "
                f"{_esc(change.path)}"
            )
        if len(report.files) > MAX_PREVIEW_FILES:
            lines.append(
                f"• … et {len(report.files) - MAX_PREVIEW_FILES} autre(s)"
            )
    else:
        lines.append("📄 Fichiers modifiés : aucun")
    lines.extend(["", f"🧭 Recommandation : {_esc(recommendation)}"])
    openapi = report.openapi
    if openapi.compared:
        lines.append(
            f"\n🔌 OpenAPI : +{len(openapi.added)} "
            f"~{len(openapi.changed)} -{len(openapi.removed)}"
        )
        operations = (
            [f"• + {_esc(operation)}" for operation in openapi.added[:5]]
            + [f"• ~ {_esc(operation)}" for operation in openapi.changed[:5]]
            + [f"• - {_esc(operation)}" for operation in openapi.removed[:5]]
        )
        if operations:
            lines.extend(operations)
    elif openapi.note:
        lines.append(f"\n🔌 OpenAPI : {_esc(openapi.note)}")

    if report.diff.strip():
        lines.extend(
            [
                "",
                "💻 Extrait du code modifié :",
                _render_diff_preview(report.diff),
            ]
        )

    lines.append("")
    if plan.proposed_tasks:
        lines.append("🧪 Plan proposé :")
        lines.extend(
            f"• {_esc(task.agent)} — {_esc(task.title)}"
            for task in plan.proposed_tasks[:8]
        )
    else:
        lines.append("🧪 Plan proposé : aucun test fonctionnel.")
    if plan.llm_analysis:
        analysis = _clean_analysis_text(plan.llm_analysis)
        if analysis:
            lines.extend(["", "💡 Analyse :", _esc(analysis)])
    warnings = report.warnings + plan.warnings
    if warnings:
        lines.append("")
        lines.extend(f"⚠️ {_esc(warning)}" for warning in warnings)
    lines.append("")
    lines.append(f"🖥️ {_esc(_stack_status_line(state, report))}")
    if plan.recommendation != RECOMMENDATION_NO_CHANGES:
        lines.append("")
        lines.append(
            "ℹ️ Aucune action tant que vous ne choisissez pas ci-dessous."
        )
    return "\n".join(lines)


def _change_keyboard(
    report: ChangeReport, plan: ChangePlan, state: dict
) -> InlineKeyboardMarkup | None:
    has_changes = plan.recommendation != RECOMMENDATION_NO_CHANGES
    synced = state.get("synced_sha")
    stack_up_to_date = isinstance(synced, str) and synced == report.head_sha
    if not has_changes and stack_up_to_date:
        return None
    short = report.head_sha[:12]
    rows = [
        [
            InlineKeyboardButton(
                "🔄 Synchroniser la stack de test",
                callback_data=f"change:sync:{short}",
            )
        ]
    ]
    if has_changes:
        rows[0].append(
            InlineKeyboardButton(
                "⏭️ Ignorer pour l'instant",
                callback_data=f"change:ignore:{short}",
            )
        )
    if report.diff.strip():
        rows.append(
            [
                InlineKeyboardButton(
                    "📄 Voir le diff complet",
                    callback_data=f"change:diff:{short}",
                )
            ]
        )
    return InlineKeyboardMarkup(rows)


def main() -> int:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    install_secret_redaction(settings.telegram_bot_token)

    if not settings.telegram_bot_token.strip():
        print(
            "TELEGRAM_BOT_TOKEN est vide dans .env : le bot Telegram ne "
            "démarre pas. Renseignez-le localement, sans le publier."
        )
        return 2

    if not settings.telegram_allowed_user_id.strip():
        print(
            "TELEGRAM_ALLOWED_USER_ID est vide dans .env : démarrage refusé "
            "pour éviter un bot sans allowlist."
        )
        return 2

    try:
        TelegramGateway(settings).run()
    except InvalidToken:
        # Le message natif de PTB peut contenir le token : on ne l'affiche pas.
        print(
            "TELEGRAM_BOT_TOKEN a été refusé par Telegram. Vérifiez sa valeur "
            "dans .env, sans la publier."
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
