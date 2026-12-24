# PROJECT_CONTEXT — Football QA Agents

Date du point de reprise : 24 décembre 2026  
Dernière action terminée : **0.10.0 — détecteur de changements (POC) + aperçu Telegram** (24 décembre 2026). `scripts/detect_changes.py` compare le dépôt `Football` au dernier SHA enregistré (`workspace/change_state.json`), classe les fichiers par zone et compare l'OpenAPI de la stack de test ; `app/orchestrator/change_plan.py` propose un plan de tests déterministe (enrichi par Gemini si activé) et une recommandation de synchronisation, sans rien exécuter. Côté Telegram, `/changes` (ou texte libre « quoi de neuf », « changements », « nouveautés ») affiche l'aperçu avec deux boutons : **Synchroniser la stack de test** (rebuild Docker explicite puis `record_baseline(..., synced=True)`) ou **Ignorer pour l'instant** (`acknowledge_changes`, sans rebuild). `--record` mémorise SHA + snapshot après validation ; sans clic/option, l'état n'est pas modifié. Suite : **213 passed**, `ruff check .` sans erreur.  
État global : **phases 1 à 9 terminées ; POC détecteur de changements livré (0.10.0)**.
> **Point de reprise — lire ceci en premier**
>
> - `main` contient les phases 1 à 8, y compris le **test réel du bot
>   Telegram** et la **phase 8** (bureau virtuel 2D).
> - Reprise : `git switch main` puis `git pull --ff-only origin main`.
> - Puis :
>   1. `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`
>   2. `.venv\Scripts\python.exe -m ruff check .` → attendu **All checks passed**
>   3. `.venv\Scripts\python.exe -m pytest` → attendu **`213 passed`**
>   4. `.venv\Scripts\python.exe -m playwright install chromium`
>   5. démarrer la stack `football-qa-test`, puis `.venv\Scripts\python.exe scripts\run_phase6_mission.py`
>   6. POC détecteur de changements : `.venv\Scripts\python.exe scripts\detect_changes.py` (aucune exécution de test ; `--record` pour mémoriser après validation) ; côté Telegram : `/changes` puis bouton **Synchroniser la stack de test** ou **Ignorer pour l'instant**
> - Le projet cible `football-qa`, les clés et la stack de test sont
>   désormais disponibles sur le PC personnel : les missions réelles y sont
>   possibles.
> - **Phase 7** : rapport Allure régénérable avec
>   `scripts\run_phase7_mission.py --mission-id <id>` ; publication Git
>   opt-in via `DEVOPS_PUBLISH_ENABLED=true` et `--publish`.
> - **Phase 8** : bureau virtuel avec
>   `scripts\run_office.py --mission-id <id>` (lecture seule, aucun lancement
>   de mission). Depuis `0.9.1`, le bot Telegram renvoie le lien direct
>   `http://127.0.0.1:5180/?mission_id=<id>` à la création d'une mission
>   (cliquable uniquement sur le PC, le bureau restant sur la boucle locale).
> - **Phase 9 (terminée)** : spécification dans `reports/phase-9-plan.md`,
>   bilan dans `reports/phase-9-hardening.md`. J0 a confirmé la baseline et
>   écrit les tests R1 à R4. J1 a livré `app/security.py` (validation des
>   identifiants, confinement des chemins, validation des références Git,
>   rédaction récursive), branché partout (workspace, DevOps, bureau, CLI,
>   scripts, rapports, Allure). J2 a durci SQLite (WAL, `busy_timeout`, retry
>   borné, mode `read_only`), la reprise du graphe (aucune tâche ni rapport
>   dupliqué), le bureau (limite SSE, `503` explicite, en-têtes de sécurité,
>   `405` pour les méthodes non supportées) et ajouté
>   `python -m app.cli doctor`. J3 a ajouté `ruff` en CI (configuration
>   minimale), aligné la version `0.9.0` et ajouté
>   `tests/test_docs_consistency.py`. J4 a produit le rapport de durcissement,
>   le runbook, la checklist sécurité et le rapport de phase 8 ; phase 9
>   **terminée**.
> - Détail et précautions : section **« Reprise sur le PC professionnel »** ci-dessous.
> - **Documentation** : toute modification met à jour `README.md`,
>   `PROJECT_CONTEXT.md` et `CHANGELOG.md`.

---

## 1. Objectif du projet

Construire un système multi-agents QA local pour l’application `football-qa`, piloté par Telegram, avec :

- un Manager et 7 agents spécialisés ;
- des missions déclenchées uniquement à la demande ;
- des tests réels sur une stack isolée ;
- des rapports et des preuves locales ;
- un bureau virtuel 2D représentant les agents et les événements réels.

### Contraintes non négociables

- Aucun LLM payant : free tier uniquement.
- ChatGPT Go n’est pas utilisable via API.
- Utiliser **Postman**, pas Bruno.
- Aucune mission automatique, aucun cron, aucune surveillance QA permanente.
- L’application cible reste locale et non exposée sur Internet.
- Base de test séparée obligatoire ; ne jamais écrire dans la base réelle.
- Approbation humaine obligatoire pour :
  - tests intrusifs ;
  - actions destructrices ;
  - action sur l’application réelle ;
  - publication externe ;
  - validation finale d’une anomalie.
- Git : branche + PR uniquement, jamais de push direct sur `main`. Depuis le
  10 novembre 2026, **l'agent fusionne lui-même** la PR après vérification
  (plus d'attente de validation humaine).
- Documentation : toute modification met à jour `README.md`,
  `PROJECT_CONTEXT.md` et `CHANGELOG.md`.
- Tests de sécurité actifs non destructifs autorisés.
- Bureau virtuel simple en 2D avec personnages SVG et événements réels.
- Projet QA natif Windows dans un venv Python.
- Tests générés dans le workspace puis promus via PR.
- Budget logiciel : 0 €, aucune carte bancaire.

---

## 2. Environnements et ports

| Élément | Réel | Test isolé |
|---|---|---|
| Frontend | `http://localhost:5174` | `http://localhost:5175` |
| API | `http://localhost:8001` | `http://localhost:8002` |
| PostgreSQL | `localhost:5433` | `localhost:5434` |
| Base | `footballqa` | `footballqa_test` |
| Projet Compose | `football-qa` | `football-qa-test` |

- Le projet QA actuel est dans `C:\Users\MAbdo\Desktop\Football\football-qa-agents`.
- Le projet cible est présent sur cette machine :
  `C:\Users\MAbdo\Desktop\Football\Football` (dépôt `Football`,
  `main` = V3). C'est le chemin attendu par `infra/docker-compose.test.yml`
  (`../../Football/...`) depuis le 24/11/2026.
- Le dossier `C:\Users\MAbdo\Desktop\Football-project\MyFinalProject` reste à
  ne pas utiliser.
- Docker Desktop est installé (`%LOCALAPPDATA%\Programs\DockerDesktop`) et le
  moteur tourne ; les 3 conteneurs `football-qa-test` (db, backend, frontend)
  sont **démarrés et sains**.
- La stack de test utilise `MOCK_FOOTBALL_API=true`.
- La base réelle est restée intacte : **5 utilisateurs / 2 favoris**.
- La base de test contient **2 utilisateurs / 0 favoris** (volume recréé le
  10 novembre 2026, comptes réensemencés via `scripts/seed_test_data.py`).
- Comptes de test : `qa.user1@example.com` et `qa.user2@example.com`.
- Le validateur d’email de l’application refuse les domaines `.test` ; utiliser `example.com`.

### Environnement Python local (vérifié le 10 novembre 2026)

- Python **3.12.10** installé en mode utilisateur via winget
  (`%LOCALAPPDATA%\Programs\Python\Python312\python.exe`).
- `.venv` recréé avec Python 3.12.10 ; dépendances `requirements.txt`
  installées.
- `.env` complété : **clés Gemini et Telegram disponibles**,
  `REAL_AGENTS_ENABLED=true`. Les valeurs ne sont jamais affichées.
- Suite de tests : `.venv\Scripts\python.exe -m pytest` → **213 passed**.
- `playwright==1.64.1` installé et **Chromium présent** dans
  `%LOCALAPPDATA%\ms-playwright` : l’exécution UI réelle fonctionne.
- Dépôt Git initialisé sur la branche `main` (commit initial `2a3c929`) ;
  `main` contient la phase 6 après le merge de la PR #1 (commit `992d007`).
  `.env` et `.venv` sont ignorés par Git.
- **GitHub CLI** `gh` 2.103.3 installé via winget et authentifié via le
  navigateur (jeton dans le keyring Windows). Aucun secret n'apparaît dans les
  fichiers du projet ni dans les rapports.

### Deux machines de travail

Le projet est utilisé sur deux PC. **Ne pas conclure à une régression ou à une
perte de projet quand un élément manque : vérifier d’abord sur quelle machine
on travaille.**

| Élément | PC professionnel | PC personnel |
|---|---|---|
| Utilisateur Windows | `stgadmin` | `MAbdo` |
| Projet QA | `C:\Users\stgadmin\Desktop\football-qa-agents` | `C:\Users\MAbdo\Desktop\Football\football-qa-agents` |
| Projet cible `football-qa` | présent (`C:\Users\stgadmin\Desktop\football-qa`) | présent (`C:\Users\MAbdo\Desktop\Football\Football`) |
| Stack de test Docker | opérationnelle | opérationnelle |
| `.env` | clés Gemini + Telegram présentes | clés Gemini + Telegram présentes |
| Python | 3.12 avec `.venv` existant | 3.12.10, `.venv` prêt |
| Tests | 213 après `git pull` sur `main` | **213 passed** |

Conséquences :

- Les **deux PC** permettent désormais les missions réelles (sondes API, UI
  Playwright, Gemini). Le bot Telegram est validé en réel ; seul le refus d’un
  **compte non autorisé** reste à rejouer avec un second compte.
- Les documents `reports/baseline.md` et les preuves historiques mentionnent
  des chemins `stgadmin` : ce sont des traces du PC professionnel, pas une
  configuration à reproduire sur le PC personnel.
- Sur le PC personnel, le projet cible est une **copie** de
  `Football` : si une correction est faite côté application, la reporter
  aussi dans la copie (ou recopier le dossier) avant de relancer une mission.

### Reprise sur le PC professionnel

La phase 6 est sur `main` depuis la **PR #1** (merge commit `992d007`,
9 novembre 2026) ; sa validation réelle et les correctifs sont arrivés par la
**PR #4** (`fix/phase6-real-run`, 10 novembre 2026). La **phase 7** (DevOps et
reporting Allure) est livrée par la **PR #11**
(`feat/phase7-devops-allure`, 11 novembre 2026).

```powershell
cd C:\Users\stgadmin\Desktop\football-qa-agents
git status                                  # vérifier l'absence de modifications locales
git switch main
git pull --ff-only origin main

.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .   # attendu : All checks passed
.venv\Scripts\python.exe -m pytest          # attendu : 213 passed
.venv\Scripts\python.exe -m playwright install chromium
```

Démarrer ensuite la stack de test, puis lancer
`scripts\run_phase6_mission.py`. Pour un rapport phase 7 :
`scripts\run_phase7_mission.py --mission-id <id>`.

> Les branches `chore/reconstruct-local-env` (PR #1),
> `docs/post-merge-status` (PR #2) et `docs/branch-cleanup` (PR #3) ont été
> supprimées après leur fusion. Tout nouveau travail part de `main` et passe
> par une pull request.

Précautions :

- Si `git status` montre des modifications locales, les committer ou les
  remiser **avant** de changer de branche.
- `.env` et `.venv` ne sont pas synchronisés par Git : les clés restent locales
  à chaque PC et les dépendances sont à réinstaller.
- Ne pas pousser sur `main` : la fusion se fait par pull request, ouverte
  **et fusionnée** par l'agent après vérification des tests.
- **GitHub CLI** (`gh` 2.103.3) est installé sur le PC personnel pour créer les
  PR ; l'authentification est stockée dans le keyring Windows. Aucun secret
  n'est documenté ni journalisé.

---

## 3. État d'avancement

### Phases terminées

- [x] **Phase 1 — baseline**
  - `GET /health` → 200.
  - UI → 200.
  - Swagger → 200.
  - 6 championnats retournés.
  - Tests backend : 4 réussis.
  - Tests de contrat API : 2 réussis.
  - Playwright : 1 réussi, 1 échec de locator ambigu (`getByText('Football QA')` trouve 3 éléments).
  - L’échec Playwright est un problème de test, pas une anomalie applicative.
  - Rapport : `reports/baseline.md`.

- [x] **Phase 2 — isolation**
  - Stack `football-qa-test` opérationnelle.
  - Base réelle inchangée.
  - Comptes de test créés via `scripts/seed_test_data.py`.
  - Tests API rejoués sur `8002` : 2 réussis.
  - Test Playwright « championships are visible » sur `5175` : 1 réussi.
  - Rapport : `reports/phase-2-isolation.md`.

- [x] **Phase 3 — socle du Manager**
  - SQLite, EventBus, 7 agents de planification, CLI, approbation, rapports.
  - 5 tests réussis.
  - Mission de démonstration `4e1c01636615` terminée.
  - Rapport : `reports/missions/4e1c01636615.md`.
  - Documentation : `reports/phase-3-manager-core.md`.

### Phase 4 — Telegram : terminée côté code (test réel en attente du token)

Déjà fait :

- [x] `python-telegram-bot==22.8` installé dans `.venv`.
- [x] `python-telegram-bot==22.8` ajouté à `requirements.txt`.
- [x] Annulation (`/stop`) branchée dans `Manager` et dans le graphe LangGraph.
- [x] Tests relancés après ces modifications : **5 réussis**.
- [x] `.env` local créé avec `TELEGRAM_ALLOWED_USER_ID` renseigné.
- [x] Créer `app/telegram/__init__.py`.
- [x] Créer `app/telegram/auth.py` : allowlist stricte par `user_id`.
- [x] Créer `app/telegram/gateway.py` : polling uniquement, aucun scheduler.
- [x] Implémenter `/start`, `/help`, `/status`, `/missions`, `/approve`, `/stop`.
- [x] Créer et exécuter une mission sur texte libre.
- [x] Exécuter les missions dans `asyncio.to_thread` (le Manager est synchrone).
- [x] Ajouter des tests d’allowlist et d’absence de mission automatique : **23 tests réussis**.
- [x] Documenter la phase 4 dans `reports/phase-4-telegram.md`.
- [x] Mettre à jour `README.md` (phase 4).
- [x] **Test réel du bot — 10 novembre 2026** : jeton chargé, polling
      démarré sans `409`, `/start`, `/help`, texte libre, `/status`,
      `/missions`, `/approve` et `/stop` validés avec `@Quaresma_QA_bot`.
      Mission réelle `8c568cce0ef4` (6/6 tâches, 0 anomalie), mission à
      approbation `8d7a1f40274d` bloquée puis approuvée, mission
      `c5d08e7742e2` annulée par `/stop` (approbation tardive ignorée).
      Détail : `reports/phase-4-telegram.md`.
- [x] Retour d'attente (0.6.6) : message immédiat `⏳ Exécution en cours…`,
      indicateur `typing` toutes les 4 s et durée finale dans la réponse.
      Validé en réel sur la mission `98943bcedbdd` (83 s, 21 `sendChatAction`).
- [ ] Test du **compte non autorisé** en réel : reporté faute de second compte
      Telegram pendant la session ; couvert par les 5 tests d'allowlist et le
      test de garde du gateway.

### Phase 5 — agents 1 à 3 : terminée côté code et validée réellement

Déjà fait :

- [x] Client Gemini free tier REST : `app/llm/gemini.py`, sans SDK payant.
- [x] Clé lue dans `.env`, jamais journalisée ni renvoyée dans une erreur.
- [x] Modèle `gemini-2.5-flash` remplacé par `gemini-3.5-flash` (HTTP 404
      « no longer available to new users » pour ce compte).
- [x] `thinkingConfig.thinkingBudget=0` activé pour Gemini 3.
- [x] Générateur Postman depuis l’OpenAPI réel : 11 requêtes, 5 dossiers.
- [x] Sondes API réelles limitées à `localhost:8002`, garde-fou sur `8001`.
- [x] Preuves JSON/Markdown UTF-8 dans le workspace, secrets expurgés.
- [x] Anomalies uniquement sur échec réel, avec reproduction et extrait.
- [x] Agents 1 à 3 réels avec repli déterministe ; agents 4 à 7 inchangés.
- [x] Reporter branché sur `probe-results.json`.
- [x] Suite complète à l’issue de la phase 5 : **41 tests réussis**.
- [x] Mission réelle `b745b4a199b7` : 21/21 sondes, 0 anomalie.
- [x] Documentation : `reports/phase-5-agents-1-3.md`.
- [x] mise à jour `README.md` (phase 5).
- [x] Test réel du bot Telegram : réalisé le 10 novembre 2026 (voir phase 4).

### Phase 6 — agents 4 et 5 : terminée et validée en réel

Déjà fait :

- [x] Agent 4 `api_automation` : génération d’une suite pytest depuis la
      collection Postman et les preuves de la phase 5, exécution réelle,
      parsing JUnit, preuves JSON/Markdown et anomalies reproductibles.
- [x] Agent 5 `ui_automation` : génération et exécution de scénarios
      Playwright, résultats JSON, captures d’écran et anomalies reproductibles.
- [x] Garde-fous : cibles limitées à `localhost:8002` et `localhost:5175` ;
      l’application réelle `8001`/`5174` est refusée.
- [x] Préflight API **et** UI avant Playwright : une stack arrêtée produit
      `blocked`, sans fausse anomalie.
- [x] Suppression des preuves périmées (JUnit, résultats UI, captures) avant
      chaque exécution.
- [x] Reporter étendu : lit `probe-results.json`,
      `api-automation-results.json` et `ui-automation-results.json`, agrège les
      anomalies réellement présentes.
- [x] `scripts/run_phase6_mission.py` : lanceur explicite d’une mission
      phase 6.
- [x] `playwright==1.64.1` ajouté aux dépendances ; Chromium installé sur le
      PC personnel.
- [x] Tests hors ligne : `tests/test_api_suite.py`,
      `tests/test_ui_suite.py`, `tests/test_phase6_agents.py`.
- [x] Suite complète : **68 tests réussis**.
- [x] Documentation : `reports/phase-6-agents-4-5.md`.
- [x] Mise à jour `README.md` (phase 6).
- [x] **PR #1 fusionnée** dans `main` (merge `992d007`).
- [x] **Exécution réelle** le 10 novembre 2026 sur le PC personnel, stack de
      test saine, mission de référence `7e30889c18cd` :
      21/21 sondes, **27/27 tests pytest API**, **11/11 scénarios
      Playwright**, **0 anomalie**.
- [x] Correctifs issus de cette exécution (PR #4) :
      littéraux Python dans la suite générée (les `false` JSON provoquaient un
      `NameError`), scénario de connexion repassant par une page publique
      (`history.state.from` renvoyait vers `/favorites`), identifiant Postman
      déterministe (`uuid5`) pour éviter un diff à chaque mission.
- [x] Test réel du bot Telegram : réalisé le 10 novembre 2026 (voir phase 4).
- [x] **Phase 7 — agents 6 et 7** : DevOps réel (branche + PR, jamais de push
      direct sur `main`, mode préparation par défaut) et reporting enrichi
      (Markdown, JSON, résultats Allure 2 standards). Validation réelle sur la
      mission `7e30889c18cd` : **59 résultats Allure**, 0 échec, rendu HTML
      généré par la CLI Allure 2.46.2 ; promotion DevOps en mode `planned`.
- [x] **Phase 8 — bureau virtuel 2D** : open space isométrique pixel art,
      huit personnages, six départements, SSE réel (EventBus + journal SQLite),
      fiche agent, passations dérivées des dépendances terminées. **Aucune
      animation aléatoire** ; sans mission, les agents restent disponibles.
      Suite du système : **161 tests passent**.

### Phases restantes

- [x] **Phase 9 — durcissement** : **terminée le 13 novembre 2026**. J0
      (baseline) : constats R1 à R4 couverts par 8 tests dans
      `tests/test_security.py`. J1 : `app/security.py` (identifiants, chemins,
      références Git, rédaction), branchement dans
      workspace/DevOps/bureau/CLI/scripts/rapports/Allure, garde-fous DevOps
      testés. J2 : SQLite WAL + `busy_timeout` + retry borné + `read_only`,
      reprise idempotente (tâches et rapport), limite SSE, en-têtes de
      sécurité, `405` explicite, commande `doctor`. J3 : `ruff` en CI,
      version `0.9.0`, cohérence documentaire testée. J4 : rapport
      `reports/phase-9-hardening.md`, runbook, checklist sécurité,
      `reports/phase-8-office.md` ; **161 passed**.
- Aucune phase suivante n'est planifiée. Les risques résiduels acceptés
  (R5, R12, R13) sont documentés dans `reports/phase-9-hardening.md`.

---

## 4. Architecture actuelle et dernières modifications

### Vue d’ensemble

```text
Telegram (polling, allowlist)  ou  CLI
                │
                ▼
        Manager (app/orchestrator/manager.py)
                │
                ▼
   Graphe LangGraph : plan → execute → review → report → finalize
                │
   ┌────────────┼─────────────┬──────────────┬─────────────┐
   ▼            ▼             ▼              ▼             ▼
QA Analyst  Test Designer  API Tester   API Auto +    QA Reporter
(Gemini)    (Gemini)       (OpenAPI +   UI Auto       (preuves réelles
                           Postman +    (pytest +     phases 5 et 6)
                           sondes HTTP)  Playwright)
```

- Le **Manager** crée la mission, planifie les tâches, applique
  l’approbation/l’annulation et publie les événements.
- Le **graphe LangGraph** exécute les tâches dans l’ordre des dépendances et
  transmet au reporter les résultats et preuves de chaque tâche.
- Les **agents 1 à 3** sont réels depuis la phase 5.
- Les **agents 4 et 5** (API Automation, UI Automation) sont réels depuis la
  phase 6 et validés **en réel** le 10 novembre 2026.
- L’**agent 6 (DevOps)** est réel depuis la phase 7 : branche dédiée, commit,
  push et pull request, sans jamais toucher `main` ni fusionner.
- L’**agent 7 (reporter)** agrège les preuves des phases 5 et 6 et produit le
  Markdown enrichi, la synthèse JSON et les résultats **Allure 2**.
- L’**EventBus** et le **store SQLite** journalisent missions, tâches et
  événements localement.
- Le **bureau virtuel** (`office/`, phase 8) lit ce même journal en lecture
  seule et le diffuse en SSE ; il n'écrit rien et ne déclenche aucune mission.

### Phase 5 — agents 1 à 3

- `app/llm/gemini.py`
  - Client REST Gemini free tier, sans SDK payant.
  - Clé lue dans `.env`, jamais journalisée ni renvoyée dans une erreur.
  - `thinkingBudget=0` pour les modèles Gemini 3.
  - Repli déterministe : une erreur LLM ne bloque pas la mission et n’invente
    aucun résultat.

- `app/tools/openapi_postman.py`
  - Analyse l’OpenAPI réel de la stack de test.
  - Génère `postman/collections/football-qa.json` (11 requêtes, dossiers
    `health`, `auth`, `users`, `favorites`, `football`).
  - Génère `postman/environments/football-qa-test.json`.
  - Ajoute les en-têtes Bearer, les corps d’exemple et les scripts de test
    Postman.

- `app/tools/api_probe.py`
  - Exécute 21 vérifications HTTP réelles.
  - Refuse toute cible autre que `localhost`/`127.0.0.1` sur le port `8002`.
  - Écrit `probe-results.json`, `probe-report.md`, `openapi.json` et
    `openapi-analysis.json` dans le workspace de mission.
  - Expurge mots de passe, jetons et en-têtes d’autorisation (`[redacted]`).
  - Ne déclare une anomalie qu’en cas d’échec réel, avec méthode, chemin,
    attendu, obtenu, reproduction et extrait de réponse.
  - Nettoie uniquement les favoris de sonde résiduels (`team_id=999001`).

- `app/agents/phase5.py`
  - `QAAnalystAgent`, `TestDesignerAgent`, `APITesterAgent`.
  - Chaque agent conserve un repli déterministe si `REAL_AGENTS_ENABLED=false`,
    si la clé est absente ou si Gemini échoue.

- `app/agents/stubs.py`
  - À l’issue de la phase 5, le `QAReporterAgent` lit `probe-results.json` et
    n’énonce que des anomalies réellement présentes.
  - Les agents 4 à 7 étaient encore inchangés à ce stade ; voir la phase 6
    ci-dessous pour l’état actuel.

- `app/orchestrator/manager.py`
  - Injecte `GeminiClient` et `ApiProbe` dans les agents réels.

- `app/orchestrator/graph.py`
  - Le contexte du reporter transporte désormais `result` et `evidence`.

### Phase 6 — agents 4 et 5

- `app/agents/phase6.py`
  - `APIAutomationAgent` et `UIAutomationAgent`, avec repli déterministe si
    `REAL_AGENTS_ENABLED=false`.
  - Une cible interdite ou indisponible produit un statut bloqué, sans
    anomalie applicative.

- `app/tools/api_suite.py`
  - Génère `api-automation/test_api_suite.py` depuis la collection Postman
    (uniquement les GET sûrs) et les preuves de la phase 5.
  - Préflight `GET /health` sur `localhost:8002`.
  - Exécution pytest, parsing JUnit, journal expurgé, résultats JSON et rapport
    Markdown.
  - Suppression du JUnit périmé avant chaque exécution.
  - Anomalie uniquement pour un test réellement en échec, avec reproduction et
    preuve.
  - Les cas Postman sont injectés en **littéraux Python** (`pformat`) : un
    `json.dumps` produisait `false`/`true` et rendait la suite non collectable.

- `app/tools/ui_suite.py`
  - Génère `ui-automation/run_ui_checks.py` (Playwright/Chromium).
  - Préflight du frontend **et** de l’API avant lancement.
  - Résultats JSON, rapport Markdown, captures d’écran en cas d’échec.
  - Suppression des résultats et captures périmés avant chaque exécution.
  - Cibles limitées à `localhost:5175` et `localhost:8002`.
  - Le scénario de connexion repasse par une page publique avant `/login` :
    un reload conserve `history.state.from`, qui renvoie vers `/favorites`.

- `app/agents/stubs.py` (phase 6)
  - Le reporter lisait `probe-results.json`,
    `api-automation-results.json` et `ui-automation-results.json`.
  - Il agrège les anomalies réellement présentes et conserve les phrases de
    repli quand aucune exécution n’a eu lieu. Depuis la phase 7, cette logique
    vit dans `app/agents/phase7.py` ; `stubs.py` ne fait que ré-exporter.

- `scripts/run_phase6_mission.py`
  - Lanceur explicite d’une mission API + UI sur la stack de test.

- `requirements.txt`
  - `playwright==1.64.1` (le navigateur Chromium s’installe séparément avec
    `python -m playwright install chromium`).

### Phase 7 — agents 6 et 7

- `app/agents/phase7.py`
  - `DevOpsAgent` : repli déterministe si `REAL_AGENTS_ENABLED=false` ;
    sinon délègue à `DevOpsPromotion` et expose branche, commit et URL de PR.
  - `QAReporterAgent` : agrège les preuves phases 5/6, écrit le rapport
    Markdown enrichi, la synthèse JSON et les résultats Allure 2.

- `app/tools/allure_report.py`
  - Écrit des fichiers `*-result.json` au **format Allure 2 standard**, sans
    dépendance supplémentaire : `uuid`, `historyId`, `fullName`, `status`,
    `statusDetails`, `stage`, `start`/`stop`, `labels`, `links`, `attachments`.
  - Attache l’extrait de réponse API, les détails d’échec et les captures
    Playwright quand elles existent ; expurge les secrets connus.
  - Écrit `environment.properties`, `executor.json`, `allure-summary.json` et
    `allure-report.md` à côté des résultats.
  - Un statut `blocked` produit un résultat `skipped` sans anomalie ; sans
    aucune preuve réelle, aucun résultat n’est généré.
  - Les identifiants sont déterministes (`uuid5`) : une régénération ne crée
    pas de doublons.

- `app/tools/devops.py`
  - Mode **préparation** par défaut : vérifie le dépôt, calcule la branche et
    les fichiers, mais n’exécute aucune commande Git mutante.
  - Mode publication (`DEVOPS_PUBLISH_ENABLED=true`) : copie les suites
    générées dans `tests/generated/<mission>/`, ajoute un manifeste
    `promotion.json`, commit sur `qa/promotion-<mission>`, push puis
    `gh pr create`.
  - Garde-fous : arbre non propre, branche locale déjà existante, dépôt absent,
    `git fetch`/`push` ou `gh` en échec ⇒ statut bloqué, sans anomalie.
  - Jamais de `--force`, jamais de push sur `main`, jamais de fusion.

- `scripts/run_phase7_mission.py`
  - Régénère explicitement le rapport d’une mission existante et prépare la
    promotion DevOps ; `--publish` sert de confirmation explicite.

- `app/orchestrator/planner.py`
  - Les instructions Git/PR rejoignent les groupes soumis à approbation ; le
    mot-clé `ci` est affiné en ` ci ` / `ci/` pour éviter les faux positifs.

- `app/orchestrator/graph.py`
  - Les preuves du reporter sont journalisées dans la tâche et dans
    l’événement `report_ready`.
  - Depuis la phase 8, chaque événement de tâche (`task_started`,
    `task_completed`, `task_failed`, `task_blocked`) porte la clé `key`, ce qui
    permet au bureau d’associer l’événement à la tâche exacte.

### Phase 8 — bureau virtuel 2D

- `app/office/catalog.py`
  - Catalogue figé des **huit personnages** (identifiants identiques à ceux du
    planificateur et du graphe), de leurs rôles, départements, couleurs et
    sprites pixel art.
  - Six départements : Direction, Analyse & Conception, Tests API,
    Automatisation UI, Infrastructure, Reporting.

- `app/office/state.py`
  - Construit l’état complet à partir du store : mission courante, statut de
    chaque agent, tâche en cours, tâches terminées, preuves, résultats Allure,
    événements et activité récente.
  - **Passations** : uniquement déduites des dépendances `depends_on` dont la
    tâche amont est terminée et portée par un autre agent. Aucune
    communication inventée.
  - Sans mission : état vide, huit agents `idle`, aucun événement.

- `app/office/stream.py`
  - `OfficeEventStream` : abonnement à l’`EventBus` en mémoire **et** relecture
    du journal SQLite, avec déduplication par identifiant. Le bureau fonctionne
    donc même si le gateway Telegram tourne dans un autre processus.
  - `wait(after_id, timeout)` ne bloque jamais indéfiniment.

- `app/office/server.py`
  - `ThreadingHTTPServer` de la bibliothèque standard, strictement local
    (`127.0.0.1`, `localhost`, `::1`), avec en-têtes de sécurité et CSP sans
    ressource distante.
  - Routes : `/`, `/api/state`, `/api/missions`, `/events` (SSE), `/api/health`.
  - Sert `office/` avec protection contre la traversée de chemins ; valide les
    identifiants de mission ; ne sert que des fichiers locaux.
  - N’exécute aucune mission et n’écrit dans aucune base.

- `office/`
  - Frontend statique sans build : `index.html`, `assets/styles.css`,
    `layout.js` (géométrie isométrique, postes, zones, décor), `sprites.js`
    (personnages pixel art), `scene.js` (scène SVG, tri en profondeur,
    déplacements) et `app.js` (SSE, rendu, panneaux, bulles).
  - Une seule bulle par agent, quatre au maximum ; file de passations limitée.
  - Veille toutes les 5 s via `setTimeout` quand le bureau est ouvert avant la
    première mission. Aucun `setInterval`, aucun `Math.random`, aucune URL
    externe.
  - Fiche agent : rôle, département, statut, tâche courante, tâches, dernier
    résultat, historique.
  - Vues Bureau, Missions, Agents et Rapports.

- `scripts/run_office.py`
  - Lanceur explicite : choisit la mission (`--mission-id`), le port
    (`--port`), ouvre éventuellement le navigateur (`--open`). Ne crée ni ne
    lance aucune mission.

- `tests/test_office.py`
  - Catalogue, statuts, passations, Allure, flux mémoire et SQLite, endpoints
    HTTP, SSE, refus d’une interface non locale, traversée de chemins, absence
    de `Math.random`/`setInterval`/URL externe, présence de `key` dans les
    événements de tâche.

### Gateway Telegram (phase 4, validé en réel)

- Polling uniquement, aucun scheduler, aucun `JobQueue`.
- Allowlist stricte sur chaque update (groupe `-1`).
- Commandes `/start`, `/help`, `/status`, `/missions`, `/approve`, `/stop`.
- Texte libre : création puis exécution d’une mission.
- Missions exécutées via `asyncio.to_thread` (Manager synchrone).
- Un seul `Manager` par processus, protégé par un verrou thread-safe.
- `SecretRedactionFilter` installé au démarrage : le jeton Telegram est
  remplacé par `[redacted]` dans tous les logs, y compris ceux d'`httpx` qui
  journalise l'URL de l'API Bot. `logs/` est ignoré par Git.
- **Retour d'attente** : sur texte libre et `/approve`, le bot répond
  immédiatement `⏳ Exécution en cours…` avant de lancer les agents, maintient
  l'indicateur « en train d'écrire » (`send_chat_action`, toutes les 4 s)
  pendant tout le traitement, puis envoie le résultat avec la durée réelle.
  Un échec de l'indicateur n'interrompt pas la mission.
- `python-telegram-bot` traite les updates **séquentiellement** (pas de
  `concurrent_updates`) : pendant une mission longue, une commande envoyée
  juste après attend la fin de l'exécution. C'est attendu ; le message d'attente
  et l'indicateur `typing` évitent toute ambiguïté.

### Vérification

```powershell
.venv\Scripts\python.exe -m pytest
# 161 passed
```

CI : `.github/workflows/tests.yml` rejoue la même suite sur chaque PR et sur
chaque push vers `main` (Python 3.12, sans clé). C'est le garde-fou avant
fusion automatique par l'agent.

Mission réelle de référence (10 novembre 2026) :

```powershell
.venv\Scripts\python.exe scripts\seed_test_data.py
.venv\Scripts\python.exe scripts\run_phase6_mission.py
# MISSION_ID=7e30889c18cd
# PROBE 21/21, API_TESTS=27 API_PASSED=27, UI_CHECKS=11 UI_PASSED=11
# API_ANOMALIES=0, UI_ANOMALIES=0
```

---

## 5. Fichiers créés ou modifiés

### Projet `football-qa-agents`

| Fichier | Rôle |
|---|---|
| `README.md` | Présentation, structure, stack, avancement |
| `.gitignore` | Exclusion des secrets, venv, artefacts, bases locales |
| `.env.example` | Modèle de configuration sans secrets |
| `.env.test.example` | Modèle de configuration de test |
| `.env` | Configuration locale réelle, **ignorée par Git** |
| `requirements.txt` | Dépendances Python, Telegram et Playwright inclus |
| `pyproject.toml` | Configuration pytest et ruff, version du projet |
| `.github/workflows/tests.yml` | CI GitHub Actions : `ruff check .` puis `pytest` sur chaque PR et sur `main` |
| `PROJECT_CONTEXT.md` | Ce point de reprise |
| `CHANGELOG.md` | Historique daté des modifications et règle de mise à jour |
| `app/__init__.py` | Package principal |
| `app/config.py` | Settings Pydantic, chemins, secrets |
| `app/security.py` | Barrière unique : identifiants, références Git, confinement de chemins, rédaction récursive |
| `app/domain/models.py` | Mission, Task, Event, AgentResult, statuts |
| `app/store/sqlite_store.py` | Stockage SQLite missions/tâches/événements |
| `app/events/bus.py` | EventBus réel avec abonnés |
| `app/agents/base.py` | Interface `BaseAgent` |
| `app/agents/phase5.py` | Agents 1 à 3 réels (Gemini, OpenAPI, Postman, sondes) |
| `app/agents/phase6.py` | Agents 4 et 5 (API Automation, UI Automation) |
| `app/agents/phase7.py` | Agents 6 et 7 (DevOps réel, reporter Allure/Markdown/JSON) |
| `app/agents/stubs.py` | Ré-exports de compatibilité vers `phase7` (plus aucun stub) |
| `app/llm/__init__.py` | Package d’intégration LLM |
| `app/llm/gemini.py` | Client Gemini free tier REST, sans fuite de clé |
| `app/tools/__init__.py` | Package des outils réels |
| `app/tools/workspace.py` | Écriture UTF-8 des preuves de mission |
| `app/tools/redaction.py` | Expurgation des secrets dans les preuves |
| `app/tools/openapi_postman.py` | Analyse OpenAPI et génération Postman (IDs stables) |
| `app/tools/api_probe.py` | Sondes API réelles, garde-fou 8002, preuves, anomalies |
| `app/tools/api_suite.py` | Suite pytest API générée, exécution, JUnit, preuves |
| `app/tools/ui_suite.py` | Scénarios Playwright générés, exécution, captures, preuves |
| `app/tools/allure_report.py` | Résultats Allure 2 standards, synthèse JSON, Markdown |
| `app/tools/devops.py` | Promotion Git sécurisée : branche, commit, push, PR |
| `app/agents/phase6.py` | Agents 4 et 5 (API Automation, UI Automation) |
| `app/orchestrator/planner.py` | Planification déterministe et détection d’approbation |
| `app/orchestrator/state.py` | `MissionState` LangGraph |
| `app/orchestrator/graph.py` | Graphe plan → execute → review → report → finalize |
| `app/orchestrator/doctor.py` | Diagnostic en lecture seule : missions bloquées, incohérences, doublons, orphelins |
| `app/orchestrator/manager.py` | Manager, cycle de mission, approbation, annulation, agents réels |
| `app/cli.py` | CLI `create`, `run`, `approve`, `status`, `events`, `list`, `demo` |
| `app/office/__init__.py` | Façade du bureau virtuel (phase 8) |
| `app/office/catalog.py` | Catalogue des 8 personnages et des 6 départements |
| `app/office/state.py` | État réel du bureau, passations, synthèse Allure |
| `app/office/stream.py` | Flux d’événements EventBus + SQLite, dédupliqué |
| `app/office/server.py` | Serveur HTTP local en lecture seule, SSE, fichiers statiques |
| `office/index.html` | Coque du bureau isométrique |
| `office/assets/styles.css` | Thème sombre pixel/game UI |
| `office/assets/layout.js` | Géométrie isométrique, postes, zones, décor |
| `office/assets/sprites.js` | Sprites pixel art des 8 agents |
| `office/assets/scene.js` | Scène SVG, tri en profondeur, déplacements |
| `office/assets/app.js` | Client SSE, rendu, panneaux, bulles, fiche agent |
| `app/telegram/__init__.py` | Package Telegram |
| `app/telegram/auth.py` | Allowlist stricte par `user_id` |
| `app/telegram/gateway.py` | Gateway Telegram en polling, sans scheduler |
| `tests/test_manager.py` | 5 tests du socle |
| `tests/test_telegram_auth.py` | 5 tests de l’allowlist |
| `tests/test_telegram_gateway.py` | 17 tests du gateway, des garde-fous, de la rédaction du jeton et du retour d'attente |
| `tests/test_gemini_client.py` | 8 tests du client Gemini (dont reprise 429/5xx et absence de fuite de clé) |
| `tests/test_openapi_postman.py` | 3 tests OpenAPI et Postman |
| `tests/test_api_probe.py` | 4 tests des sondes, du garde-fou et des anomalies |
| `tests/test_phase5_agents.py` | 6 tests des agents phase 5 et du reporter |
| `tests/test_api_suite.py` | 6 tests de la suite pytest API générée |
| `tests/test_ui_suite.py` | 9 tests de la suite Playwright et des garde-fous |
| `tests/test_phase6_agents.py` | 9 tests des agents 4/5 et du reporter |
| `tests/test_allure_report.py` | 6 tests des résultats Allure 2 et des synthèses |
| `tests/test_phase7_agents.py` | 17 tests DevOps (garde-fous, rédaction, timeouts), reporter enrichi et approbation Git/PR |
| `tests/test_office.py` | 13 tests du bureau : catalogue, état, passations, SSE, serveur, garanties frontend |
| `tests/test_security.py` | 27 tests de non-fuite : identifiants, chemins, références Git, secrets sentinelles (bureau, rapports, Allure) |
| `tests/test_office_security.py` | 5 tests de la surface HTTP du bureau : méthodes, en-têtes, limite SSE |
| `tests/test_store_robustness.py` | 10 tests SQLite : verrou, corruption, WAL, `read_only`, retry |
| `tests/test_manager_recovery.py` | 6 tests de reprise idempotente : tâches et rapport non dupliqués |
| `tests/test_docs_consistency.py` | 3 tests de cohérence version, nombre de tests et commandes |
| `infra/docker-compose.test.yml` | Stack de test isolée |
| `scripts/seed_test_data.py` | Création des comptes de test |
| `scripts/run_phase5_mission.py` | Lanceur explicite d’une mission phase 5 |
| `scripts/run_phase6_mission.py` | Lanceur explicite d’une mission phase 6 API + UI |
| `scripts/run_phase7_mission.py` | Rapport Allure/Markdown/JSON et promotion DevOps d’une mission |
| `scripts/run_office.py` | Lanceur local du bureau virtuel, en lecture seule |
| `postman/collections/football-qa.json` | Collection Postman réelle (11 requêtes) |
| `postman/environments/football-qa-test.json` | Environnement Postman de test |
| `reports/baseline.md` | Baseline |
| `reports/phase-2-isolation.md` | Validation isolation |
| `reports/phase-3-manager-core.md` | Validation socle Manager |
| `reports/phase-4-telegram.md` | Validation connexion Telegram (code + test réel) |
| `reports/phase-5-agents-1-3.md` | Validation phase 5 |
| `reports/phase-6-agents-4-5.md` | Validation phase 6 (hors ligne + réel) |
| `reports/phase-7-agents-6-7.md` | Validation phase 7 (Allure + DevOps) |
| `reports/phase-8-office.md` | Bilan de la phase 8 : bureau virtuel, garanties, limites |
| `reports/phase-9-plan.md` | Plan détaillé de la phase 9 (spécification, jalons, DoD) |
| `reports/phase-9-hardening.md` | Rapport final de la phase 9 : constats R1–R14, correctifs, runbook, checklist, DoD |
| `reports/missions/4e1c01636615.md` | Rapport de mission de démonstration (local, ignoré par Git) |
| `reports/missions/b745b4a199b7.md` | Rapport de la mission phase 5 de référence (local) |
| `reports/missions/7e30889c18cd.md` | Rapport de la mission phase 6 validée en réel (local) |
| `workspace/missions/b745b4a199b7/` | Preuves de la mission phase 5 (locales) |
| `workspace/missions/7e30889c18cd/` | Preuves de la mission phase 6 réelle (locales) |
| `workspace/missions.db` | Base SQLite locale des missions |
| `logs/telegram-gateway.log` | Journal local du gateway (ignoré par Git, jeton masqué) |
| `workspace/missions/.gitkeep` | Maintien du dossier |
| `reports/missions/.gitkeep` | Maintien du dossier |

### Application cible `football-qa`

Aucun fichier métier n’a été modifié.  
Les artefacts Playwright générés pendant le baseline ont été supprimés.  
Le dépôt `football-qa` est resté propre.

---

## 6. Décisions techniques prises

- **Orchestration** : LangGraph 1.2.20 + logique déterministe.
- **LLM** : Gemini free tier principal (`gemini-3.5-flash`), Groq/Mistral en secours.
- **Gemini** : API REST directe, sans SDK payant ; `thinkingBudget=0` pour Gemini 3 ; erreurs réduites au code HTTP ; clé jamais journalisée.
- **Modèle Gemini** : `gemini-2.5-flash` et `gemini-2.5-flash-lite` renvoient HTTP 404 « no longer available to new users » pour ce compte ; `gemini-3.5-flash` est le modèle validé.
- **Telegram** : `python-telegram-bot` 22.8, polling, allowlist stricte.
- **Veilleur Telegram** : minimal, toujours actif ; Manager/agents démarrés uniquement sur message autorisé.
- **Aucun scheduler** : pas de `JobQueue`, pas de cron, pas de mission automatique.
- **Exécution** : missions lancées via `asyncio.to_thread` car le Manager est synchrone.
- **Stockage** : SQLite local pour le pilotage QA, indépendant de PostgreSQL.
- **Base de test** : PostgreSQL `5434`, backend `8002`, frontend `5175`.
- **Mode football** : `MOCK_FOOTBALL_API=true` pour des tests déterministes.
- **Rapports** : Markdown/JSON enrichis et résultats **Allure 2** standards générés en Python, sans dépendance ajoutée ; CLI Allure optionnelle pour le rendu HTML.
- **DevOps** : mode préparation par défaut ; publication opt-in via `DEVOPS_PUBLISH_ENABLED=true` (+ `--publish` sur le lanceur). Toujours branche `qa/promotion-<mission>` + PR, jamais de push direct sur `main`, jamais de `--force`, jamais de fusion automatique.
- **Bureau virtuel** : frontend statique séparé, sans build, servi par un
  serveur `http.server` local en lecture seule. SSE alimenté par l'`EventBus`
  et le journal SQLite (dédupliqué). Passations dérivées des seules
  dépendances terminées, une bulle par agent (4 max), aucune animation
  aléatoire, aucune ressource externe, écoute strictement locale.
- **Sécurité (phase 9, J1)** : barrière unique `app/security.py`.
  `validate_mission_id` (`^[A-Za-z0-9_-]{1,64}$`) pour tout identifiant ;
  `validate_git_ref` refuse `-`, espaces, `..`, `@{` et caractères réservés ;
  `ensure_within` confine les écritures au dossier de mission ; `known_secrets`
  et `redact_structure` expurgent les secrets configurés avant sérialisation
  (bureau, SSE, `/api/missions`, rapports Markdown/JSON, Allure, DevOps). La
  publication DevOps exige le double opt-in : configuration **et** absence de
  refus explicite ; `publish=True` seul ne contourne pas
  `DEVOPS_PUBLISH_ENABLED=false`.
- **Robustesse runtime (phase 9, J2)** : SQLite en `journal_mode=WAL`,
  `busy_timeout=5000`, `synchronous=NORMAL`, clés étrangères actives ; tout
  échec de verrou est retenté **3 fois** (0,1 s × tentative) puis converti en
  `StorageError` explicite. `SqliteStore(read_only=True)` ouvre en
  `mode=ro` sans schéma ni PRAGMA d'écriture, pour `python -m app.cli doctor`
  (diagnostic sans mutation). La reprise d'une mission réutilise les tâches
  existantes par `key`, ignore les tâches `COMPLETED` et ne régénère pas un
  rapport déjà présent. Le bureau accepte au plus **12 flux SSE** (réglable,
  minimum 1) et répond `503` au-delà ; toute méthode autre que `GET` reçoit
  `405` + `Allow: GET`, et chaque réponse porte les en-têtes de sécurité.
- **Qualité (phase 9, J3)** : `ruff==0.17.4` épinglé dans
  `requirements-dev.txt` (outil de développement, jamais runtime) et exécuté
  avant `pytest` en CI. Configuration minimale : ligne 100, `E`, `F`, `I`,
  `B` ; `scripts/*.py` ignorent `E402` (ajustement de `sys.path`). Version du
  projet **0.9.0**, alignée sur la première version du CHANGELOG par
  `tests/test_docs_consistency.py`. `mypy` n'est pas ajouté : décision
  documentée, le coût d'un typage progressif dépasse le bénéfice immédiat.
- **Documentation finale (phase 9, J4)** : un rapport unique
  `reports/phase-9-hardening.md` centralise les constats R1 à R14, les
  correctifs, le runbook et la Definition of Done ; `reports/phase-8-office.md`
  comble l'absence de rapport de phase 8 (constat R14). Trois risques sont
  **acceptés et documentés** plutôt que corrigés : **R5** (un handler de log
  ajouté après l'installation du filtre de rédaction reste hors périmètre),
  **R12** (texte Telegram entrant non borné avant persistance, allowlist d'un
  seul utilisateur) et **R13** (pas de rotation automatique des logs, rotation
  manuelle documentée). Aucun de ces risques n'expose de secret hors du poste
  local.
- **Lien bureau dans Telegram (0.9.1)** : la réponse de création de mission
  (exécution immédiate ou approbation requise) et celle d'un `/approve`
  incluent le lien `OFFICE_URL/?mission_id=<id>`. `OFFICE_URL` vaut par défaut
  `http://127.0.0.1:5180` ; une valeur vide supprime la ligne. Le lien est
  purement informatif : le bureau reste local, en lecture seule, et une page
  suit une seule mission.
- **Jira/Xray/Squash** : non retenus.
- **Git** : branche + PR uniquement, jamais de push direct sur `main`. Fusion réalisée par l'agent (décision du 10 novembre 2026, remplace la validation humaine).
- **CI** : GitHub Actions, `ruff check .` puis `pytest` sur chaque PR et sur `main` (Python 3.12, sans clé). Garde-fou qui remplace la relecture humaine avant fusion.
- **Gemini** : les `429` et `5xx` sont retentés (3 tentatives, backoff 1 s puis 2 s, plafond 8 s) ; erreurs réseau et `4xx` définitifs immédiats ; repli déterministe après échec.
- **Agents actuels** : agents 1 à 3 réels (phase 5), agents 4 et 5 réels et validés en réel (phase 6), agent 6 (DevOps) et agent 7 (reporter Allure) réels depuis la phase 7. Aucune anomalie inventée.
- **Automatisation API** : suite pytest générée depuis les GET sûrs de la collection Postman ; JUnit + JSON + Markdown ; cible limitée à `localhost:8002` ; cas injectés en littéraux Python, jamais en JSON.
- **Automatisation UI** : Playwright/Chromium, cible limitée à `localhost:5175` et API `localhost:8002` ; préflight UI + API ; captures en cas d’échec ; connexion testée depuis une page publique (pas après une redirection protégée).
- **Postman (identifiants)** : UUID déterministe (`uuid5`) pour la collection et l’environnement, afin que la régénération ne produise pas de diff parasite.
- **Playwright** : `playwright==1.64.1` ; le navigateur s’installe séparément (`python -m playwright install chromium`).
- **Sondes API** : cible strictement limitée à `localhost`/`127.0.0.1:8002` ; l’application réelle `8001` est refusée.
- **Anomalies** : uniquement sur échec réel, avec reproduction et extrait de preuve.
- **Postman** : collection générée depuis l’OpenAPI réel, pas de collection écrite à la main.
- **Email de test** : `example.com` car `.test` est refusé par le validateur.

---

## 7. Configuration, secrets et restes à faire

`.env` est présent et ignoré par Git. Il a été **complété le 10 novembre 2026**
avec les clés Gemini et Telegram. Aucune valeur de secret n’est reproduite
dans ce document.

État vérifié au moment du point de reprise :

| Variable | État |
|---|---|
| `TELEGRAM_ALLOWED_USER_ID` | renseigné dans `.env` (identifiant non reproduit ici) |
| `TELEGRAM_BOT_TOKEN` | **renseigné** → test réel du bot possible |
| `GEMINI_API_KEY` | **renseignée** → agents 1 à 3 réellement enrichis |
| `LLM_MODEL` | `gemini-3.5-flash` |
| `REAL_AGENTS_ENABLED` | `true` |
| `TEST_API_URL` | `http://localhost:8002` |
| `TEST_UI_URL` | `http://localhost:5175` |
| `TEST_USER1_EMAIL` / `TEST_USER2_EMAIL` | comptes de test locaux |
| `DEVOPS_PUBLISH_ENABLED` | `false` par défaut → mode préparation, aucune opération Git mutante |
| `DEVOPS_REMOTE` / `DEVOPS_BASE_BRANCH` | `origin` / `main` |
| `DEVOPS_REPO_DIR` | racine du dépôt (par défaut, celle du projet) |
| `DEVOPS_TIMEOUT_SECONDS` | `120` |
| `ALLURE_RESULTS_DIR` | `reports/allure-results` (fichiers JSON Allure standard) |
| `GROQ_API_KEY` / `MISTRAL_API_KEY` | non utilisés |

Sans clé, le système reste utilisable : les 161 tests passent et les agents
réels basculent sur leur repli déterministe.

Historique utile :

- Les deux clés avaient d’abord été déposées dans
  `C:\Users\stgadmin\Desktop\football-qa\.env` (application cible), puis
  copiées dans `football-qa-agents\.env` sans affichage.
- Elles ont été récupérées sur le PC personnel le 10 novembre 2026 et placées
  dans `football-qa-agents\.env` (seul fichier lu par `app/config.py`).
- Ne jamais afficher, journaliser ou coller ces valeurs dans le chat, un
  rapport ou une preuve.

### Configuration Telegram — validée en réel le 10 novembre 2026

- `TELEGRAM_BOT_TOKEN` est renseigné et le bot `@Quaresma_QA_bot` a été testé
  en réel : polling sans `409`, commandes `/start`, `/help`, `/status`,
  `/missions`, `/approve`, `/stop` et texte libre validés.
- Mission réelle créée depuis Telegram : `8c568cce0ef4` (6/6 tâches,
  21/21 sondes, 27/27 tests API, 11/11 scénarios UI, 0 anomalie).
- Garde-fou : la mission `8d7a1f40274d` (publication externe) est restée à
  `created` sans exécution jusqu’à `/approve`. L’annulation `c5d08e7742e2`
  est restée `cancelled` malgré une approbation tardive.
- **Fuite de jeton corrigée** : `httpx` journalisait l’URL de l’API Bot. Un
  `SecretRedactionFilter` masque désormais le jeton (`[redacted]`) dans tous
  les logs ; `logs/` est ignoré par Git. Par précaution, régénérer le jeton via
  BotFather si le fichier de log a circulé, puis mettre à jour `.env` sans
  afficher la nouvelle valeur.
- **Retour d’attente validé en réel** (0.6.6) : mission `98943bcedbdd` en 83 s,
  message d’attente immédiat, 21 `sendChatAction`, réponse finale avec durée.
- Reste à faire : test d’un **compte non autorisé** en réel (second compte
  Telegram indisponible pendant la session).
### Configuration Gemini

- `GEMINI_API_KEY` est renseignée et `REAL_AGENTS_ENABLED=true` : les agents 1
  à 3 sont réellement enrichis (constaté sur les missions du 10 novembre 2026).
- Le free tier peut renvoyer une erreur passagère (429/quota) : le repli
  déterministe s’applique alors sans bloquer la mission. Ne pas interpréter ce
  repli comme une anomalie applicative.
- Ne pas revenir à `gemini-2.5-flash` ni `gemini-2.5-flash-lite` : HTTP 404
  pour ce compte.
- Ne jamais exposer la clé dans une URL de rapport, un log ou une preuve.

---

## 8. Comment reprendre dans une nouvelle conversation

### Étape 0 — vérifier l’environnement et la machine

Identifier d’abord la machine : `stgadmin` = PC professionnel (projet cible et
clés disponibles) ; `MAbdo` = PC personnel (projet cible, clés, Chromium et
stack de test également disponibles depuis le 10 novembre 2026).

```powershell
cd C:\Users\MAbdo\Desktop\Football\football-qa-agents

# Tests du système QA
.venv\Scripts\python.exe -m pytest

# Stack de test (nécessite le projet cible football-qa)
docker compose -f infra/docker-compose.test.yml -p football-qa-test ps
```

Si `.venv` est absent (nouvelle machine) :

```powershell
# Python 3.12 requis (pyproject.toml : requires-python >= 3.12)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# Uniquement pour l'exécution UI réelle (pas nécessaire pour pytest)
.venv\Scripts\python.exe -m playwright install chromium
```

Si `.env` est absent : le recréer depuis `.env.example`
(`Copy-Item .env.example .env`). Les clés peuvent rester vides.

Si la stack n’est pas démarrée :

```powershell
docker compose -f infra/docker-compose.test.yml -p football-qa-test up --build -d --wait
```

> **Prérequis** : le projet cible doit être présent dans le dossier voisin
> `Football` (le compose référence `../../Football/backend` et
> `../../Football/frontend`). Sur cette machine, il est présent en
> `C:\Users\MAbdo\Desktop\Football\Football`.

Vérifier :

```powershell
Invoke-WebRequest -UseBasicParsing http://localhost:8002/health
Invoke-WebRequest -UseBasicParsing http://localhost:5175/
```

Attendu : `161 passed` et stack `healthy` sur `8002`, `5434` et `5175`.
Ne jamais sonder `8001` avec les outils du projet.

### Étape 1 — vérifier l’état livré

```powershell
# Comptes de test (base de test recréée)
.venv\Scripts\python.exe scripts\seed_test_data.py

# Preuves de la mission de référence phase 6 (locales, ignorées par Git)
Get-ChildItem workspace\missions\7e30889c18cd -Recurse

# Collection Postman
Get-Content postman\collections\football-qa.json -TotalCount 20
```

Attendu : 21/21 sondes, 27/27 tests API, 11/11 scénarios UI, 0 anomalie,
11 requêtes Postman. Les rapports de mission sont **locaux** et absents d’un
clone frais : c’est normal.

### Étape 2 — relancer une mission phase 5 (optionnel)

```powershell
.venv\Scripts\python.exe scripts\run_phase5_mission.py
```

Le script refuse de s’exécuter si `REAL_AGENTS_ENABLED=false`. Il crée une
mission explicite, exécute les agents 1 à 3, écrit les preuves et affiche
`PROBE_CHECKS`, `PROBE_PASSED`, `PROBE_ANOMALIES`.

### Étape 2 bis — relancer une mission phase 6 API + UI (optionnel)

```powershell
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe scripts\run_phase6_mission.py
```

Le script refuse de s’exécuter si `REAL_AGENTS_ENABLED=false`. Il génère et
exécute la suite pytest API puis les scénarios Playwright, écrit les preuves et
affiche `API_STATUS`, `API_TESTS`, `API_PASSED`, `API_FAILED`,
`API_ANOMALIES` et l’équivalent UI.

> Résultat attendu sur une stack saine : `API_TESTS=27`, `API_PASSED=27`,
> `UI_CHECKS=11`, `UI_PASSED=11`, anomalies à `0`. Un statut `blocked` signifie
> que la stack est arrêtée, pas qu’une anomalie a été trouvée.

### Étape 3 — bot Telegram : test réel effectué

Le 10 novembre 2026, le gateway a été lancé et validé en réel :

```powershell
.venv\Scripts\python.exe -m app.telegram.gateway
```

Résultats (détail : `reports/phase-4-telegram.md`) :

- `/start` et `/help` répondent conformément aux textes du gateway ;
- un texte libre crée **et exécute** une mission réelle (`8c568cce0ef4`,
  0 anomalie) ;
- `/status <id>` affiche mission, tâches et dernier événement ;
- `/missions` liste les missions récentes ;
- `/approve <id>` lève explicitement le garde-fou (`8d7a1f40274d`) ;
- `/stop <id>` annule (`c5d08e7742e2`, `cancelled`) ;
- aucun scheduler, aucun `JobQueue`, aucun `409` Telegram.

> Reste à rejouer : le refus d’un message venant d’un **compte non autorisé**,
> dès qu’un second compte Telegram est disponible. Lancer ensuite
> `.venv\Scripts\python.exe -m app.telegram.gateway` avec les logs dans
> `logs/telegram-gateway.log`.

### Étape 4 — prochaine phase de développement

**Phase 9 — durcissement** : sécurité, robustesse et documentation finale. Les
phases 1 à 8 sont terminées ; la phase 8 (bureau virtuel 2D) est livrée et
couverte par **161 tests**. Le bureau s'ouvre avec
`.venv\Scripts\python.exe scripts\run_office.py --mission-id <id>` ; il est en
lecture seule et ne déclenche aucune mission.

### En cas de problème connu

| Symptôme | Cause probable | Action |
|---|---|---|
| `Gemini a répondu HTTP 404` | modèle obsolète | garder `LLM_MODEL=gemini-3.5-flash` |
| `Conception Gemini indisponible (GeminiError)` | quota/429 du free tier | repli déterministe normal ; relancer plus tard, aucune anomalie applicative |
| `GEMINI_API_KEY absente` | clé dans le mauvais `.env` | vérifier `football-qa-agents\.env`, ne pas afficher la valeur |
| `UnsafeTargetError` | cible autre que `localhost:8002` | corriger `TEST_API_URL`, ne pas viser `8001` |
| `UnsafeUiTargetError` | cible UI autre que `localhost:5175` | corriger `TEST_UI_URL` |
| `Playwright n'a produit aucun résultat` | navigateur Chromium absent | `python -m playwright install chromium` |
| `API_STATUS=blocked` en phase 6 | API de test arrêtée | démarrer la stack `football-qa-test` |
| tests lents ou appels réels | `REAL_AGENTS_ENABLED=true` dans l’environnement | les tests forcent déjà `false` ; vérifier les overrides |
| accents illisibles en console | rendu PowerShell | les fichiers sont UTF-8 ; lire avec Python si besoin |
| jeton Telegram dans un log | `httpx` journalise l’URL de l’API Bot | `SecretRedactionFilter` actif depuis 0.6.6 ; vérifier `TOKEN_IN_LOG=False` et ne jamais publier le log |
| bot muet pendant une mission | exécution longue, updates traités séquentiellement | normal : message d'attente + indicateur `typing` depuis 0.6.6 ; ne pas conclure à un blocage |
| `DEVOPS_STATUS=planned` | `DEVOPS_PUBLISH_ENABLED=false` (valeur par défaut) | normal : aucune opération Git ; activer la variable et `--publish` pour publier |
| promotion DevOps bloquée « arbre non propre » | modifications locales non commitées | committer ou remiser avant de relancer |
| promotion bloquée « branche existe déjà » | `qa/promotion-<mission>` déjà créée | supprimer la branche locale ou réutiliser la PR existante |
| `ALLURE_TOTAL=0` | aucune preuve réelle pour la mission | exécuter d’abord les phases 5/6 ; aucun résultat n’est inventé |

---

## 9. Commandes utiles

```powershell
# Tests du système QA
.venv\Scripts\python.exe -m pytest

# Mission réelle phase 5 (explicite, sur la stack de test)
.venv\Scripts\python.exe scripts\run_phase5_mission.py

# Navigateur requis pour l'exécution UI réelle
.venv\Scripts\python.exe -m playwright install chromium

# Mission réelle phase 6 API + UI (explicite, sur la stack de test)
.venv\Scripts\python.exe scripts\run_phase6_mission.py

# Rapport phase 7 (Allure + Markdown/JSON) et promotion DevOps en mode préparation
.venv\Scripts\python.exe scripts\run_phase7_mission.py --mission-id <mission_id>

# Publication réelle : DEVOPS_PUBLISH_ENABLED=true dans .env, puis confirmation
.venv\Scripts\python.exe scripts\run_phase7_mission.py --mission-id <mission_id> --publish

# Rendu HTML Allure (CLI gratuite et optionnelle)
allure serve reports\allure-results\<mission_id>

# Bureau virtuel 2D en lecture seule (mission la plus récente)
.venv\Scripts\python.exe scripts\run_office.py

# Bureau virtuel 2D sur une mission précise, port choisi
.venv\Scripts\python.exe scripts\run_office.py --mission-id <mission_id> --port 5180

# Gateway Telegram (polling, allowlist)
.venv\Scripts\python.exe -m app.telegram.gateway

# Créer une mission
.venv\Scripts\python.exe -m app.cli create "Analyse l'application et propose un plan de test."

# Exécuter une mission
.venv\Scripts\python.exe -m app.cli run <mission_id>

# Approuver et exécuter
.venv\Scripts\python.exe -m app.cli approve <mission_id>

# Statut
.venv\Scripts\python.exe -m app.cli status <mission_id>

# Événements
.venv\Scripts\python.exe -m app.cli events <mission_id>

# Liste des missions
.venv\Scripts\python.exe -m app.cli list

# Mission de démonstration
.venv\Scripts\python.exe -m app.cli demo
```

---

## 10. Avertissements importants

- La console PowerShell peut mal afficher l’UTF-8 ; les fichiers sont bien en UTF-8.
- Utiliser Python pour vérifier le contenu des rapports si nécessaire.
- Ne pas écrire dans la base réelle `footballqa`.
- Ne pas lancer de mission automatique.
- Ne pas ajouter de scheduler.
- Ne pas publier d’anomalie sans preuve.
- Ne pas pousser directement sur `main`.
- Ne pas afficher, journaliser ou envoyer les secrets Telegram/Gemini.
- Les sondes refusent toute cible autre que `localhost:8002`.
- Le projet `football-qa-agents` est initialisé en Git sur `main` (commit initial `2a3c929`).
- Le travail se fait sur **deux PC** : PC professionnel (`stgadmin`) et PC personnel (`MAbdo`, actuel). Les deux disposent désormais du projet cible, des clés et de la stack de test.
- Le projet cible utilisé sur le PC personnel est `C:\Users\MAbdo\Desktop\Football\Football` (dépôt `Football`, `main` = V3), voisin de `football-qa-agents`. `Football-project\MyFinalProject` reste à ne pas utiliser.
- `.env` contient les clés Gemini et Telegram et `REAL_AGENTS_ENABLED=true` ; ne jamais afficher ces valeurs.
- Les agents 4 et 5 (API Automation, UI Automation) sont réels et validés **en réel** (27/27 API, 11/11 UI, 0 anomalie, mission `7e30889c18cd`).
- Les agents 6 (DevOps) et 7 (reporter) sont réels depuis la phase 7. Le DevOps ne pousse jamais sur `main`, ne force jamais un push et ne fusionne jamais : il ouvre une PR. Le mode préparation est le comportement par défaut.
- Les résultats Allure 2 sont standards et autonomes ; la CLI Allure n’est qu’un rendu HTML optionnel. Ne jamais déclarer un résultat Allure sans preuve réelle.
- Chromium est installé sur le PC personnel ; l’agent UI y exécute réellement Playwright.
- Les agents 1 à 3 dépendent du free tier Gemini : une erreur passagère (quota/429) déclenche le repli déterministe sans bloquer la mission ni créer d’anomalie.
- Le bot Telegram est validé en réel (10 novembre 2026) ; le test d’un compte non autorisé reste à rejouer avec un second compte. Le jeton est masqué dans les logs par `SecretRedactionFilter`.
- Les rapports et preuves de mission sont **locaux** (`reports/missions/`, `workspace/missions/`) et ignorés par Git : leur absence après un clone est normale.
- Le **bureau virtuel** (`office/`) est strictement en **lecture seule** : il lit le store SQLite et l’`EventBus`, n’écrit rien, ne crée et ne lance aucune mission. Il refuse toute interface non locale (seuls `127.0.0.1`, `localhost` et `::1` sont acceptés).
- Toute animation du bureau (statut, bulle, déplacement) doit rester **dérivée d’un événement ou d’une dépendance réelle**. Ne jamais ajouter de communication, de déplacement ou d’activité décorative.
- Aucune nouvelle phase ne doit démarrer sans demande explicite.

---

## 11. Résumé en une phrase

Le socle QA local (baseline, isolation, Manager, gateway Telegram, rapports,
approbation, annulation), la phase 5 (agents 1 à 3 réels avec Gemini
`gemini-3.5-flash`, collection Postman, sondes API limitées à `localhost:8002`),
la phase 6 (agents 4 et 5 : suite pytest API et scénarios Playwright), la
phase 7 (agent DevOps branche + PR, reporting Markdown/JSON et Allure 2) et la
phase 8 (bureau virtuel isométrique en lecture seule, huit personnages,
événements réels via SSE, passations dérivées des dépendances) fonctionnent
dans un environnement Python 3.12.10 natif, le bot Telegram est validé en réel
(mission `8c568cce0ef4` à 0 anomalie), et les **161 tests passent**. La mission
de référence `7e30889c18cd` (10 novembre 2026) a réussi 21/21 sondes, 27/27
tests API et 11/11 scénarios UI avec 0 anomalie ; sa régénération phase 7
produit **59 résultats Allure** valides et un rendu HTML Allure CLI 2.46.2. Le
bureau virtuel s’ouvre avec `scripts\run_office.py` sans jamais inventer
d’activité. Le projet se poursuit à la phase 9 (durcissement).
