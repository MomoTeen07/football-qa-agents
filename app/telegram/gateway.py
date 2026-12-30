from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import threading
import time
from collections.abc import Callable
from difflib import get_close_matches
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import InvalidToken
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

from app.config import Settings, get_settings
from app.domain.models import Mission, MissionStatus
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
from app.security import ensure_within, validate_mission_id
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
MAX_PREVIEW_FILES = 25
RECENT_MISSIONS_LIMIT = 10
SECRET_PLACEHOLDER = "[redacted]"
# Telegram n'affiche « en train d'écrire… » que quelques secondes : on le répète.
TYPING_INTERVAL_SECONDS = 4.0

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

KNOWN_COMMANDS = (
    "start",
    "help",
    "changes",
    "change",
    "testchange",
    "testanalyst",
    "testdesign",
    "testapi",
    "testui",
    "testdevops",
    "testall",
    "testreport",
    "missions",
    "status",
    "approve",
    "stop",
)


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

        application = Application.builder().token(token).build()

        # Contrôle de l'allowlist avant tout autre handler, pour chaque update.
        application.add_handler(TypeHandler(Update, self._guard), group=-1)

        application.add_handler(CommandHandler("start", self._start))
        application.add_handler(CommandHandler("help", self._help))
        application.add_handler(CommandHandler("changes", self._changes))
        application.add_handler(CommandHandler("change", self._changes))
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

        await self._reply(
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
            ),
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

        await self._reply(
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
        )
        await self._reply(
            update,
            _mission_result_text(mission, duration_s=duration_s),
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

        await self._reply(
            update,
            _waiting_text(
                mission.id, "créée", office_url=self.settings.office_url
            ),
        )
        mission, duration_s = await self._run_mission_with_feedback(
            update, mission.id
        )
        cleared = False
        if mission.status == MissionStatus.COMPLETED:
            cleared = await asyncio.to_thread(
                clear_pending_change, self.settings, head_sha=pending_head
            )
        result_text = _mission_result_text(mission, duration_s=duration_s)
        if cleared:
            result_text += "\n✅ Changements marqués comme testés."
        await self._reply(update, result_text)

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
        await self._reply(update, "⏳ Analyse des changements en cours…")
        typing_task = asyncio.create_task(self._typing_loop(update))
        try:
            report, plan = await asyncio.to_thread(self._detect_and_plan)
        except (ChangeDetectionError, ValueError) as exc:
            await self._reply(update, f"⚠️ Détection impossible : {exc}")
            return
        finally:
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await typing_task
        state = await asyncio.to_thread(load_state, self.settings)
        markup = _change_keyboard(report, plan, state)
        await self._reply(
            update, _change_preview_text(report, plan, state), markup=markup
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
        await self._reply(
            update,
            f"📄 Diff complet ({base} → {report.head_sha[:10]})\n\n"
            f"{report.diff.strip()}",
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
            await self._reply(
                update,
                "⏳ Synchronisation de la stack de test en cours…\n"
                "Reconstruction Docker (--build) puis redémarrage : cela peut "
                "prendre plusieurs minutes.",
            )
            result = await asyncio.to_thread(self._sync_runner)
            if not result.ok:
                await self._reply(
                    update,
                    "❌ Échec de la synchronisation de la stack de test.\n"
                    f"Détail : {result.detail}\n"
                    "Référence non enregistrée : la stack reste sur son état "
                    "précédent.",
                )
                return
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
    ) -> tuple[Mission, float]:
        """Exécute la mission en gardant l'utilisateur informé de l'attente.

        L'indicateur « en train d'écrire » est renvoyé périodiquement tant que
        le Manager travaille, puis arrêté. La durée réelle est retournée pour
        être affichée dans la réponse finale.
        """
        started = time.monotonic()
        typing_task = asyncio.create_task(self._typing_loop(update))
        try:
            mission = await self._run_mission(mission_id, approved=approved)
        finally:
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await typing_task
        return mission, time.monotonic() - started

    async def _typing_loop(self, update: Update) -> None:
        """Maintient l'indicateur d'activité Telegram pendant l'exécution."""
        get_bot = getattr(update, "get_bot", None)
        bot = get_bot() if callable(get_bot) else None
        chat_id = getattr(update.effective_message, "chat_id", None)
        if bot is None or chat_id is None:
            return

        while True:
            try:
                await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Un échec d'indicateur ne doit jamais interrompre la mission.
                logger.debug("Indicateur d'activité Telegram indisponible.")
                return
            await asyncio.sleep(TYPING_INTERVAL_SECONDS)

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
    ) -> None:
        message = update.effective_message
        if message is None:
            return

        first = True
        for start in range(0, max(len(text), 1), MAX_MESSAGE_LENGTH):
            chunk = text[start : start + MAX_MESSAGE_LENGTH]
            try:
                if first and markup is not None:
                    await message.reply_text(chunk, reply_markup=markup)
                else:
                    await message.reply_text(chunk)
            except Exception:
                # Aucun détail technique ni secret n'est journalisé.
                logger.warning("Échec de l'envoi d'une réponse Telegram.")
                return
            first = False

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


def _mission_result_text(
    mission: Mission,
    title: str | None = None,
    *,
    duration_s: float | None = None,
) -> str:
    lines = [title or "Mission exécutée", f"ID : {mission.id}"]
    lines.append(f"Statut : {mission.status.value}")
    if duration_s is not None:
        lines.append(f"Durée : {duration_s:.0f} s")
    if mission.report_path:
        lines.append(f"Rapport : {mission.report_path}")
    return "\n".join(lines)


def _diff_excerpt(diff: str, limit: int = MAX_PREVIEW_DIFF_CHARS) -> str:
    text = diff.rstrip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    return cut.rstrip() + "\n…"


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
        f"📌 Référence comparée : {base} → {report.head_sha[:10]}",
        f"🌿 Branche : {report.head_ref}",
        f"📦 Commits : {len(report.commits)} · Fichiers : {len(report.files)}",
    ]
    if report.commits:
        lines.append("")
        lines.append("📝 Commits :")
        for commit in report.commits[:5]:
            lines.append(f"• {commit}")
        if len(report.commits) > 5:
            lines.append(f"• … et {len(report.commits) - 5} autre(s)")
    lines.append("")
    if report.files:
        lines.append(f"📄 Fichiers modifiés ({len(report.files)}) :")
        for change in report.files[:MAX_PREVIEW_FILES]:
            lines.append(f"• {change.status} [{change.zone}] {change.path}")
        if len(report.files) > MAX_PREVIEW_FILES:
            lines.append(
                f"• … et {len(report.files) - MAX_PREVIEW_FILES} autre(s)"
            )
    else:
        lines.append("📄 Fichiers modifiés : aucun")
    lines.extend(["", f"🧭 Recommandation : {recommendation}"])
    openapi = report.openapi
    if openapi.compared:
        lines.append(
            f"\n🔌 OpenAPI : +{len(openapi.added)} ~{len(openapi.changed)} "
            f"-{len(openapi.removed)}"
        )
        operations = (
            [f"• + {operation}" for operation in openapi.added[:5]]
            + [f"• ~ {operation}" for operation in openapi.changed[:5]]
            + [f"• - {operation}" for operation in openapi.removed[:5]]
        )
        if operations:
            lines.extend(operations)
    elif openapi.note:
        lines.append(f"\n🔌 OpenAPI : {openapi.note}")

    if report.diff.strip():
        lines.extend(
            [
                "",
                "💻 Extrait du code modifié :",
                _diff_excerpt(report.diff),
            ]
        )

    lines.append("")
    if plan.proposed_tasks:
        lines.append("🧪 Plan proposé :")
        lines.extend(
            f"• {task.agent} — {task.title}"
            for task in plan.proposed_tasks[:8]
        )
    else:
        lines.append("🧪 Plan proposé : aucun test fonctionnel.")
    if plan.llm_analysis:
        analysis = _clean_analysis_text(plan.llm_analysis)
        if analysis:
            lines.extend(["", "💡 Analyse :", analysis])
    warnings = report.warnings + plan.warnings
    if warnings:
        lines.append("")
        lines.extend(f"⚠️ {warning}" for warning in warnings)
    lines.append("")
    lines.append(f"🖥️ {_stack_status_line(state, report)}")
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
