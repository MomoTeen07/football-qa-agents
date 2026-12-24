from __future__ import annotations

from pathlib import Path

import pytest
from telegram import InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from app.config import Settings
from app.telegram.gateway import TelegramGateway
from app.tools.change_detector import (
    ChangeDetectionError,
    ChangeReport,
    FileChange,
    OpenApiChanges,
    load_state,
    record_baseline,
)
from app.tools.stack_sync import SyncResult

ALLOWED_USER_ID = 496100274
HEAD = "b" * 40
OLD = "c" * 40
SPEC = {"openapi": "3.1.0", "paths": {"/health": {"get": {"summary": "ok"}}}}


class FakeMessage:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[str] = []
        self.markups: list[object] = []

    async def reply_text(self, text: str, reply_markup=None) -> None:
        self.replies.append(text)
        self.markups.append(reply_markup)


class FakeUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class FakeCallbackQuery:
    def __init__(self, data: str) -> None:
        self.data = data
        self.answered = 0

    async def answer(self) -> None:
        self.answered += 1


class FakeUpdate:
    def __init__(
        self,
        text: str = "",
        user_id: int | None = ALLOWED_USER_ID,
        data: str | None = None,
    ) -> None:
        self.effective_user = FakeUser(user_id) if user_id is not None else None
        self.effective_message = FakeMessage(text)
        self.callback_query = FakeCallbackQuery(data) if data is not None else None


class FakeDetector:
    def __init__(self, *results: ChangeReport | Exception) -> None:
        self.results = list(results)
        self.calls = 0
        self.fetches: list[bool] = []

    def detect(self, *, fetch: bool = True) -> ChangeReport:
        self.calls += 1
        self.fetches.append(fetch)
        result = self.results[min(self.calls - 1, len(self.results) - 1)]
        if isinstance(result, Exception):
            raise result
        return result


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        telegram_bot_token="123456:TESTTOKEN",
        telegram_allowed_user_id=str(ALLOWED_USER_ID),
        mission_db_path=tmp_path / "missions.db",
        workspace_dir=tmp_path / "workspace",
        real_agents_enabled=False,
    )


def make_report(
    *,
    head: str = HEAD,
    files: list[FileChange] | None = None,
    openapi: OpenApiChanges | None = None,
    spec: dict | None = None,
) -> ChangeReport:
    return ChangeReport(
        repo_dir="C:/Football",
        head_ref="origin/main",
        head_sha=head,
        base_sha="a" * 40,
        baseline_kind="recorded",
        commits=["bbb feat: tri des passeurs"],
        files=files or [],
        openapi=openapi or OpenApiChanges(compared=True),
        openapi_spec=spec,
    )


def make_gateway(
    tmp_path: Path,
    detector: FakeDetector,
    *,
    sync_result: SyncResult | None = None,
):
    settings = make_settings(tmp_path)
    sync_calls: list[SyncResult] = []
    result = sync_result or SyncResult(True, 1.5, "Stack reconstruite.")

    def forbidden_manager():
        raise AssertionError("Le Manager ne doit pas être créé pour /changes.")

    def runner() -> SyncResult:
        sync_calls.append(result)
        return result

    gateway = TelegramGateway(
        settings,
        manager_factory=forbidden_manager,  # type: ignore[arg-type]
        change_detector_factory=lambda: detector,
        sync_runner=runner,
    )
    return gateway, settings, sync_calls


def change_report() -> ChangeReport:
    return make_report(
        files=[
            FileChange("M", "backend/app/api/football.py", "api"),
            FileChange("M", "frontend/src/pages/ScorersPage.jsx", "ui"),
        ],
        openapi=OpenApiChanges(
            compared=True, added=["GET /api/football/scorers?type=assists"]
        ),
        spec=SPEC,
    )


@pytest.mark.asyncio
async def test_changes_command_shows_preview_and_buttons_without_state(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, settings, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate()

    await gateway._changes(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert replies[0] == "⏳ Analyse des changements en cours…"
    text = replies[-1]
    assert "Détecteur de changements — aperçu" in text
    assert "Synchronisation de la stack de test recommandée" in text
    assert "api_automation" in text
    assert "ui_automation" in text
    assert "GET /api/football/scorers?type=assists" in text
    assert "Stack de test : inconnue" in text
    markup = update.effective_message.markups[-1]
    assert isinstance(markup, InlineKeyboardMarkup)
    buttons = markup.inline_keyboard[0]
    assert [button.callback_data for button in buttons] == [
        f"change:sync:{HEAD[:12]}",
        f"change:ignore:{HEAD[:12]}",
    ]
    assert not (settings.workspace_dir / "change_state.json").exists()
    assert detector.fetches == [True]


@pytest.mark.asyncio
async def test_changes_command_no_changes_and_synced_has_no_keyboard(
    tmp_path: Path,
) -> None:
    report = make_report(spec=SPEC)
    detector = FakeDetector(report)
    gateway, settings, _ = make_gateway(tmp_path, detector)
    record_baseline(settings, report, synced=True)

    update = FakeUpdate()
    await gateway._changes(update, None)  # type: ignore[arg-type]

    text = update.effective_message.replies[-1]
    assert "Aucun changement" in text
    assert "alignée" in text
    assert update.effective_message.markups[-1] is None


@pytest.mark.asyncio
async def test_changes_command_behind_stack_offers_sync_button(
    tmp_path: Path,
) -> None:
    old_report = make_report(head=OLD, spec=SPEC)
    settings = make_settings(tmp_path)
    record_baseline(settings, old_report, synced=True)
    detector = FakeDetector(make_report(spec=SPEC))
    gateway = TelegramGateway(
        settings,
        manager_factory=lambda: (_ for _ in ()).throw(AssertionError()),
        change_detector_factory=lambda: detector,
        sync_runner=lambda: SyncResult(True, 0.1, "ok"),
    )
    update = FakeUpdate()

    await gateway._changes(update, None)  # type: ignore[arg-type]

    text = update.effective_message.replies[-1]
    assert "Aucun changement" in text
    assert "en retard" in text
    markup = update.effective_message.markups[-1]
    assert isinstance(markup, InlineKeyboardMarkup)
    buttons = markup.inline_keyboard[0]
    assert [button.callback_data for button in buttons] == [
        f"change:sync:{HEAD[:12]}"
    ]


@pytest.mark.asyncio
async def test_changes_command_reports_detection_error(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(ChangeDetectionError("dépôt introuvable"))
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate()

    await gateway._changes(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert replies[0] == "⏳ Analyse des changements en cours…"
    assert "Détection impossible : dépôt introuvable" in replies[-1]
    assert update.effective_message.markups[-1] is None


@pytest.mark.asyncio
async def test_free_text_change_keyword_routes_to_preview_not_mission(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="Qu'est-ce qui a changé ?")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert replies[0] == "⏳ Analyse des changements en cours…"
    assert "Détecteur de changements — aperçu" in replies[-1]
    assert update.effective_message.markups[-1] is not None


@pytest.mark.asyncio
async def test_bare_word_change_is_accepted_as_preview_with_loading(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="change")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert replies[0] == "⏳ Analyse des changements en cours…"
    assert "Détecteur de changements — aperçu" in replies[-1]
    assert update.effective_message.markups[-1] is not None


@pytest.mark.asyncio
async def test_unknown_command_suggests_the_closest_command(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="/change")

    await gateway._unknown_command(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "Commande inconnue : /change" in reply
    assert "Vouliez-vous dire /changes ?" in reply
    assert detector.calls == 0


@pytest.mark.asyncio
async def test_unknown_command_without_match_returns_generic_help(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="/nimportequoi")

    await gateway._unknown_command(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert reply == (
        "Commande inconnue. Utilisez /help pour afficher les commandes."
    )


@pytest.mark.asyncio
async def test_bare_command_name_without_slash_gets_a_hint(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="help")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "Commande incomplète : tapez `/help`" in reply
    assert detector.calls == 0


@pytest.mark.asyncio
async def test_callback_sync_rebuilds_records_state_and_confirms(
    tmp_path: Path,
) -> None:
    report = change_report()
    detector = FakeDetector(report, report)
    gateway, settings, sync_calls = make_gateway(tmp_path, detector)
    update = FakeUpdate(data=f"change:sync:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    assert update.callback_query.answered == 1
    replies = update.effective_message.replies
    assert "Synchronisation de la stack de test en cours" in replies[0]
    assert "✅ Stack de test synchronisée et démarrée" in replies[-1]
    assert "Référence enregistrée" in replies[-1]
    assert len(sync_calls) == 1
    assert detector.calls == 2
    state = load_state(settings)
    assert state["last_sha"] == HEAD
    assert state["synced_sha"] == HEAD
    assert state["synced_at"]
    assert state["openapi"] == SPEC


@pytest.mark.asyncio
async def test_callback_sync_failure_keeps_state_unchanged(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, settings, sync_calls = make_gateway(
        tmp_path,
        detector,
        sync_result=SyncResult(False, 0.4, "build en échec"),
    )
    update = FakeUpdate(data=f"change:sync:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert "❌ Échec de la synchronisation" in replies[-1]
    assert "build en échec" in replies[-1]
    assert len(sync_calls) == 1
    assert not (settings.workspace_dir / "change_state.json").exists()


@pytest.mark.asyncio
async def test_callback_ignore_advances_reference_without_sync(
    tmp_path: Path,
) -> None:
    old_report = make_report(head=OLD, spec=SPEC)
    settings = make_settings(tmp_path)
    record_baseline(settings, old_report, synced=True)
    detector = FakeDetector(make_report(files=[FileChange("M", "docs/X.md", "docs")]))
    sync_calls: list[SyncResult] = []

    def runner() -> SyncResult:
        sync_calls.append(SyncResult(True, 0.1, "ok"))
        return sync_calls[-1]

    gateway = TelegramGateway(
        settings,
        manager_factory=lambda: (_ for _ in ()).throw(AssertionError()),
        change_detector_factory=lambda: detector,
        sync_runner=runner,
    )
    update = FakeUpdate(data=f"change:ignore:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "Changements marqués comme vus" in reply
    assert "Aucune synchronisation de la stack de test" in reply
    assert "en retard" in reply
    assert sync_calls == []
    state = load_state(settings)
    assert state["last_sha"] == HEAD
    assert state["synced_sha"] == OLD
    assert state["openapi"] == SPEC


@pytest.mark.asyncio
async def test_callback_stale_sha_is_refused_without_sync(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, settings, sync_calls = make_gateway(tmp_path, detector)
    update = FakeUpdate(data="change:sync:deadbeef0000")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    assert "ont évolué depuis cet aperçu" in update.effective_message.replies[-1]
    assert sync_calls == []
    assert detector.calls == 1
    assert not (settings.workspace_dir / "change_state.json").exists()


@pytest.mark.asyncio
async def test_callback_unauthorized_user_is_ignored(tmp_path: Path) -> None:
    detector = FakeDetector(change_report())
    gateway, _, sync_calls = make_gateway(tmp_path, detector)
    update = FakeUpdate(user_id=999, data=f"change:sync:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    assert update.effective_message.replies == []
    assert update.callback_query.answered == 0
    assert detector.calls == 0
    assert sync_calls == []


def test_application_registers_changes_command_and_callback_handler(
    tmp_path: Path,
) -> None:
    gateway, _, _ = make_gateway(tmp_path, FakeDetector(change_report()))
    application = gateway.build_application()
    handlers = [
        handler
        for group in application.handlers.values()
        for handler in group
    ]
    commands = {
        command
        for handler in handlers
        if isinstance(handler, CommandHandler)
        for command in handler.commands
    }
    assert "changes" in commands
    assert any(isinstance(handler, CallbackQueryHandler) for handler in handlers)
