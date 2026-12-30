from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram import InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from app.config import Settings
from app.domain.models import Mission, MissionStatus
from app.telegram.gateway import (
    TelegramGateway,
    _clean_analysis_text,
    _mission_result_text,
)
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
        self.parse_modes: list[str | None] = []
        self.edits: list[str] = []

    async def reply_text(
        self,
        text: str,
        reply_markup=None,
        parse_mode: str | None = None,
    ) -> None:
        self.replies.append(text)
        self.markups.append(reply_markup)
        self.parse_modes.append(parse_mode)

    async def edit_text(self, text: str, **kwargs: object) -> "FakeMessage":
        self.edits.append(text)
        return self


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
    diff: str = "",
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
        diff=diff,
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
        diff=(
            "diff --git a/backend/app/api/football.py b/backend/app/api/football.py\n"
            "- sort = goals\n"
            "+ sort = goals | assists\n"
        ),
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
    assert "backend/app/api/football.py" in text
    assert "💻 Extrait du code modifié :" in text
    assert "+ sort = goals | assists" in text
    markup = update.effective_message.markups[-1]
    assert isinstance(markup, InlineKeyboardMarkup)
    buttons = markup.inline_keyboard[0]
    assert [button.callback_data for button in buttons] == [
        f"change:sync:{HEAD[:12]}",
        f"change:ignore:{HEAD[:12]}",
    ]
    diff_buttons = markup.inline_keyboard[1]
    assert [button.callback_data for button in diff_buttons] == [
        f"change:diff:{HEAD[:12]}"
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
async def test_free_text_change_keyword_is_disabled(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="Qu'est-ce qui a changé ?")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert replies == [
        "Texte libre désactivé. Utilisez une commande explicite de /help "
        "(ex. /changes, /testchange, /testapi, /testall)."
    ]
    assert detector.calls == 0


@pytest.mark.asyncio
async def test_bare_word_change_is_disabled(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="change")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    assert "Texte libre désactivé" in update.effective_message.replies[-1]
    assert detector.calls == 0


@pytest.mark.asyncio
async def test_unknown_command_suggests_the_closest_command(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="/changez")

    await gateway._unknown_command(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "Commande inconnue : /changez" in reply
    assert "Vouliez-vous dire /change ?" in reply or "Vouliez-vous dire /changes ?" in reply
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
async def test_bare_command_name_without_slash_is_disabled(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(text="help")

    await gateway._free_text(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "Texte libre désactivé" in reply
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
    pending = state["pending_change"]
    assert pending["base_sha"] == "a" * 40
    assert pending["head_sha"] == HEAD
    assert pending["api"] is True
    assert pending["ui"] is True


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
    assert "change" not in commands
    for expected in (
        "testchange",
        "testanalyst",
        "testdesign",
        "testapi",
        "testui",
        "testdevops",
        "testall",
        "testreport",
    ):
        assert expected in commands
    assert any(isinstance(handler, CallbackQueryHandler) for handler in handlers)


@pytest.mark.asyncio
async def test_post_init_registers_commands_for_autocomplete(
    tmp_path: Path,
) -> None:
    gateway, _, _ = make_gateway(tmp_path, FakeDetector(change_report()))
    registered: list[list[object]] = []

    class FakeBot:
        async def set_my_commands(self, commands: list[object]) -> None:
            registered.append(commands)

    fake_application = SimpleNamespace(bot=FakeBot())
    await gateway._post_init(fake_application)  # type: ignore[arg-type]

    assert len(registered) == 1
    commands = [command.command for command in registered[0]]
    assert "changes" in commands
    assert "testchange" in commands
    assert "change" not in commands
    assert "testapi" in commands


def test_clean_analysis_text_removes_markdown_and_adds_bullets() -> None:
    raw = (
        "Voici l'analyse : * **Fonctionnalité modifiée** : renommage du "
        "projet dans `docker-compose.yml`. * **Risque** : configuration."
    )
    cleaned = _clean_analysis_text(raw)
    assert "**" not in cleaned and "`" not in cleaned
    assert cleaned.splitlines() == [
        "• Voici l'analyse :",
        "• Fonctionnalité modifiée : renommage du projet dans docker-compose.yml.",
        "• Risque : configuration.",
    ]


def test_clean_analysis_text_truncates_on_word_boundary() -> None:
    cleaned = _clean_analysis_text("mot " * 200, limit=50)
    assert cleaned.endswith("…")
    assert len(cleaned) <= 51
    assert "mo…" not in cleaned


class FakeMissionManager:
    def __init__(self, *, requires_approval: bool = False) -> None:
        self.requires_approval = requires_approval
        self.created: list[str] = []
        self.scopes: list[str | None] = []
        self.runs: list[tuple[str, bool]] = []
        self.mission: Mission | None = None

    def create_mission(
        self, instruction: str, *, scope: str | None = None
    ) -> Mission:
        self.created.append(instruction)
        self.scopes.append(scope)
        self.mission = Mission(
            instruction=instruction,
            scope=scope,
            requires_approval=self.requires_approval,
        )
        return self.mission

    def run_mission(self, mission_id: str, *, approved: bool = False) -> Mission:
        self.runs.append((mission_id, approved))
        assert self.mission is not None
        self.mission.status = MissionStatus.COMPLETED
        return self.mission

    def close(self) -> None:
        return None


def make_gateway_with_manager(
    tmp_path: Path,
    detector: FakeDetector,
    manager: FakeMissionManager,
):
    settings = make_settings(tmp_path)
    gateway = TelegramGateway(
        settings,
        manager_factory=lambda: manager,  # type: ignore[arg-type]
        change_detector_factory=lambda: detector,
        sync_runner=lambda: SyncResult(True, 0.2, "ok"),
    )
    return gateway, settings


@pytest.mark.asyncio
async def test_callback_diff_sends_full_diff(tmp_path: Path) -> None:
    detector = FakeDetector(change_report())
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(data=f"change:diff:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    reply = update.effective_message.replies[-1]
    assert "📄 Diff complet" in reply
    assert "+ sort = goals | assists" in reply
    assert "<pre>" in reply
    assert "diff --git" not in reply
    assert update.effective_message.parse_modes[-1] == "HTML"
    assert detector.calls == 1


@pytest.mark.asyncio
async def test_full_diff_hides_git_headers_and_splits_per_file(
    tmp_path: Path,
) -> None:
    diff = (
        "diff --git a/backend/app/api/football.py b/backend/app/api/football.py\n"
        "index 92ee8f3..c784aa8 100644\n"
        "--- a/backend/app/api/football.py\n"
        "+++ b/backend/app/api/football.py\n"
        "@@ -20,4 +20,6 @@ from app.services.football_service import (\n"
        " router = APIRouter(prefix=\"/api/football\")\n"
        "+# Demo\n"
        "+\n"
        " MatchStatus = Literal[\n"
        "diff --git a/README.md b/README.md\n"
        "index 1111111..2222222 100644\n"
        "--- a/README.md\n"
        "+++ b/README.md\n"
        "@@ -1 +1 @@\n"
        "-ancien\n"
        "+nouveau\n"
    )
    report = make_report(
        files=[
            FileChange("M", "backend/app/api/football.py", "api"),
            FileChange("M", "README.md", "docs"),
        ],
        diff=diff,
    )
    detector = FakeDetector(report)
    gateway, _, _ = make_gateway(tmp_path, detector)
    update = FakeUpdate(data=f"change:diff:{HEAD[:12]}")

    await gateway._change_callback(update, None)  # type: ignore[arg-type]

    replies = update.effective_message.replies
    assert len(replies) == 2
    assert "backend/app/api/football.py" in replies[0]
    assert "+1 −0" in replies[0] or "+2 −0" in replies[0]
    assert "README.md" in replies[1]
    assert "−1" in replies[1] or "-1" in replies[1]
    combined = "\n".join(replies)
    assert "diff --git" not in combined
    assert "index 92ee8f3" not in combined
    assert "--- a/backend" not in combined
    assert "+++ b/backend" not in combined
    assert "@@ -20,4 +20,6 @@" in combined
    assert "+# Demo" in combined
    assert "-ancien" in combined
    assert "+nouveau" in combined
    assert all(mode == "HTML" for mode in update.effective_message.parse_modes)


def test_diff_preview_escapes_html_and_hides_git_headers() -> None:
    from app.telegram.gateway import _render_diff_preview

    diff = (
        "diff --git a/app.py b/app.py\n"
        "index 111..222 100644\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1 < 2\n"
        "+x = 3 < 4 & y\n"
    )

    rendered = _render_diff_preview(diff)

    assert "<pre>" in rendered and "</pre>" in rendered
    assert "diff --git" not in rendered
    assert "index 111" not in rendered
    assert "-x = 1 &lt; 2" in rendered
    assert "+x = 3 &lt; 4 &amp; y" in rendered


def test_progress_text_shows_step_percentage_and_elapsed() -> None:
    from app.telegram.gateway import _format_elapsed, _progress_text

    assert _format_elapsed(75) == "01:15"
    assert _format_elapsed(3725) == "1:02:05"
    text = _progress_text(
        "mission-1",
        75,
        (2, 5, "api_tester"),
        office_url="http://127.0.0.1:5180",
    )
    assert "étape 2/5 (40 %)" in text
    assert "Temps écoulé : 01:15" in text
    assert "api_tester" in text
    assert "http://127.0.0.1:5180/?mission_id=mission-1" in text


def test_progress_text_marks_finalization_before_100_percent() -> None:
    from app.telegram.gateway import _progress_text

    text = _progress_text("mission-1", 30, (5, 5, None))
    assert "étape 5/5 (99 %)" in text
    assert "Temps écoulé : 00:30" in text


def test_split_html_chunks_keeps_pre_blocks_balanced() -> None:
    from app.telegram.gateway import _split_html_chunks

    text = "intro\n<pre>" + "\n".join(f"+ ligne {i}" for i in range(50)) + "</pre>"
    chunks = _split_html_chunks(text, limit=120)

    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk) <= 120
        assert chunk.count("<pre>") == chunk.count("</pre>")
    rebuilt = "\n".join(
        chunk.removeprefix("<pre>").removesuffix("</pre>") for chunk in chunks
    )
    assert all(f"+ ligne {i}" in rebuilt for i in range(50))


@pytest.mark.asyncio
async def test_testchange_after_sync_runs_targeted_scope_and_clears_pending(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    manager = FakeMissionManager()
    gateway, settings = make_gateway_with_manager(tmp_path, detector, manager)

    await gateway._change_callback(
        FakeUpdate(data=f"change:sync:{HEAD[:12]}"), None  # type: ignore[arg-type]
    )
    assert "pending_change" in load_state(settings)

    update = FakeUpdate()
    await gateway._testchange(update, None)  # type: ignore[arg-type]

    assert manager.scopes == ["all"]
    assert "API + UI" in manager.created[0]
    assert len(manager.runs) == 1
    assert manager.runs[0][1] is False
    assert "pending_change" not in load_state(settings)
    assert "Changements marqués comme testés" in update.effective_message.replies[-1]


@pytest.mark.asyncio
async def test_testchange_api_only_uses_api_scope(tmp_path: Path) -> None:
    report = make_report(
        files=[FileChange("M", "backend/app/api/football.py", "api")],
        openapi=OpenApiChanges(compared=True, changed=["GET /api/football/scorers"]),
        spec=SPEC,
        diff="diff --git a/backend/app/api/football.py b/backend/app/api/football.py",
    )
    settings = make_settings(tmp_path)
    record_baseline(settings, report, synced=True)
    manager = FakeMissionManager()
    gateway = TelegramGateway(
        settings,
        manager_factory=lambda: manager,  # type: ignore[arg-type]
        change_detector_factory=lambda: FakeDetector(report),
        sync_runner=lambda: SyncResult(True, 0.1, "ok"),
    )

    await gateway._testchange(FakeUpdate(), None)  # type: ignore[arg-type]

    assert manager.scopes == ["api"]
    assert "API" in manager.created[0]
    assert "UI" not in manager.created[0]


@pytest.mark.asyncio
async def test_testchange_without_pending_does_not_create_mission(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    manager = FakeMissionManager()
    gateway, _ = make_gateway_with_manager(tmp_path, detector, manager)

    update = FakeUpdate()
    await gateway._testchange(update, None)  # type: ignore[arg-type]

    assert manager.created == []
    assert "ne sont pas synchronisés" in update.effective_message.replies[-1]


@pytest.mark.asyncio
async def test_testchange_without_changes_reports_nothing_pending(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(make_report(files=[], openapi=OpenApiChanges(compared=True)))
    manager = FakeMissionManager()
    gateway, _ = make_gateway_with_manager(tmp_path, detector, manager)

    update = FakeUpdate()
    await gateway._testchange(update, None)  # type: ignore[arg-type]

    assert manager.created == []
    assert "Aucun changement en attente de test" in update.effective_message.replies[-1]


@pytest.mark.asyncio
async def test_testchange_docs_only_clears_pending_without_mission(
    tmp_path: Path,
) -> None:
    report = make_report(
        files=[FileChange("M", "docs/NOTES.md", "docs")],
        openapi=OpenApiChanges(compared=True),
    )
    settings = make_settings(tmp_path)
    record_baseline(settings, report, synced=True)
    manager = FakeMissionManager()
    gateway = TelegramGateway(
        settings,
        manager_factory=lambda: manager,  # type: ignore[arg-type]
        change_detector_factory=lambda: FakeDetector(report),
        sync_runner=lambda: SyncResult(True, 0.1, "ok"),
    )

    update = FakeUpdate()
    await gateway._testchange(update, None)  # type: ignore[arg-type]

    assert manager.created == []
    assert "aucun test fonctionnel nécessaire" in update.effective_message.replies[-1]
    assert "pending_change" not in load_state(settings)


@pytest.mark.asyncio
async def test_testreport_sends_latest_report_and_validates_id(
    tmp_path: Path,
) -> None:
    detector = FakeDetector(change_report())
    gateway, settings, _ = make_gateway(tmp_path, detector)
    reports_dir = Path(settings.reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "abc123.md").write_text("# Rapport test\nOK", encoding="utf-8")

    update = FakeUpdate()
    await gateway._testreport(update, None)  # type: ignore[arg-type]
    assert "# Rapport test" in update.effective_message.replies[-1]

    bad = FakeUpdate()
    context = SimpleNamespace(args=["../secret"])
    await gateway._testreport(bad, context)  # type: ignore[arg-type]
    assert "Identifiant de mission invalide" in bad.effective_message.replies[-1]


def test_mission_result_hides_local_path_as_code_and_links_report() -> None:
    mission = Mission(
        instruction="Test API",
        status=MissionStatus.COMPLETED,
        report_path=r"C:\Users\MAbdo\Desktop\Football\reports\missions\abc.md",
    )

    text = _mission_result_text(
        mission,
        duration_s=19.4,
        office_url="http://127.0.0.1:5180",
    )

    assert f'<code>{mission.report_path}</code>' in text
    assert f'href="http://127.0.0.1:5180/report/{mission.id}"' in text
    assert "Ouvrir le rapport" in text
    assert "Durée : 19 s" in text
    assert "Statut : completed" in text
