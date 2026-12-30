# Football QA Agents

[![Tests](https://github.com/MomoTeen07/football-qa-agents/actions/workflows/tests.yml/badge.svg)](https://github.com/MomoTeen07/football-qa-agents/actions/workflows/tests.yml)

Système multi-agents QA pour tester l'application locale `football-qa`.

## Principes

- Fonctionnement uniquement à la demande, déclenché par Telegram.
- Aucun test périodique, aucun planificateur, aucune mission automatique.
- Base de données de test isolée : jamais d'écriture dans la base réelle.
- Secrets stockés dans `.env`, exclus de Git.
- Rapports et preuves conservés localement.

## Suivi des modifications

- **`CHANGELOG.md`** est la source de vérité chronologique : chaque
  modification notable y ajoute une entrée datée.
- Toute modification doit aussi mettre à jour **`README.md`** et
  **`PROJECT_CONTEXT.md`**. Une PR n'est pas terminée si l'un des trois fichiers
  est en retard.
- Dernière entrée publiée : **0.13.0 — Bureau virtuel enrichi et image live
  Telegram** (30 décembre 2026). Phase 8 consolidée : rapports lisibles, image
  live pendant les missions, filtres et plein écran. Phase 9 terminée ; rapport final :
  `reports/phase-9-hardening.md`.

## Intégration continue

`.github/workflows/tests.yml` exécute `python -m ruff check .` puis
`python -m pytest` sur chaque pull
request et sur chaque push vers `main` (Python 3.12, sans clé, sans réseau).
Comme les PR sont fusionnées par l'agent, ce workflow est le garde-fou avant
fusion ; il peut aussi être lancé manuellement (`workflow_dispatch`).

## Structure

```text
.github/              CI GitHub Actions (pytest sur chaque PR)
CHANGELOG.md          Historique daté des modifications
app/                  Manager, agents, outils, événements
app/llm/              Ancien client Gemini (désactivé, conservé pour référence)
app/tools/            OpenAPI, Postman, sondes, suites, Allure, DevOps
office/               Bureau virtuel 2D
postman/              Collections et environnements Postman
infra/                Stack Docker de test
scripts/              Scripts de préparation et de mission
workspace/            Espaces de travail par mission
reports/              Rapports de baseline, Allure et synthèses
tests/                Tests du système multi-agents
```

## État de l'environnement local (12 novembre 2026)

- Python **3.12.10** natif (obligatoire : `requires-python >= 3.12`).
- `.venv` recréé et dépendances `requirements.txt` installées.
- `.env` complété : **clé Telegram disponible**,
  `REAL_AGENTS_ENABLED=true` → agents réels actifs. Les valeurs ne sont
  jamais affichées ni versionnées.
- `.venv\Scripts\python.exe -m pytest` → **242 passed**.
- `playwright==1.64.1` installé et **Chromium présent** dans
  `%LOCALAPPDATA%\ms-playwright` : l'exécution UI réelle est possible.
- Projet cible `football-qa` présent à côté du projet QA
  (`C:\Users\MAbdo\Desktop\Football\Football`).
- Stack de test `football-qa-test` construite et saine (`8002`/`5175`/`5434`).
- **GitHub CLI** `gh` 2.103.3 installé via winget et authentifié via le
  navigateur ; le jeton reste dans le keyring Windows, jamais dans le projet.

Sans clé, tous les tests passent : les agents sont **entièrement déterministes**
et Gemini est désactivé. Pour le bot Telegram, renseigner
`TELEGRAM_BOT_TOKEN` dans `.env`, sans jamais l'afficher.

## Deux machines de travail

Le projet est utilisé sur deux PC. Un élément manquant sur l'un n'est pas une
régression : il faut d'abord identifier la machine.

| Élément | PC professionnel | PC personnel |
|---|---|---|
| Utilisateur | `stgadmin` | `MAbdo` |
| Projet cible `football-qa` | présent | présent |
| Stack de test Docker | opérationnelle | opérationnelle |
| Clés Telegram | présente dans `.env` | présente dans `.env` |
| Tests unitaires | à jour après `git pull` sur `main` | **242 passed** |

Les deux PC permettent désormais les missions réelles. Sur le PC personnel, le
projet cible est une copie de travail du dépôt `Football` ; en cas de
doute sur la version, comparer les deux dossiers avant de conclure à une
régression.

## Pull request et reprise sur le PC professionnel

La phase 6 a été **fusionnée** via la **PR #1** (merge commit `992d007`,
9 novembre 2026) : `main` contient l'automatisation API/UI et le reporter
étendu. Sa **validation en réel** et les correctifs associés arrivent par la
**PR #4** (`fix/phase6-real-run`, 10 novembre 2026). La **phase 7** (DevOps et
reporting Allure) est livrée par la **PR #11** (11 novembre 2026).

### Depuis `main` (recommandé)

```powershell
cd C:\Users\stgadmin\Desktop\football-qa-agents
git status                                  # vérifier l'absence de modifications locales
git switch main
git pull --ff-only origin main

.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .   # attendu : All checks passed
.venv\Scripts\python.exe -m pytest          # attendu : 161 passed
.venv\Scripts\python.exe -m playwright install chromium
```

Démarrer ensuite la stack de test, puis lancer
`scripts\run_phase6_mission.py`. Pour régénérer un rapport Allure/Markdown/JSON
et préparer une promotion DevOps : `scripts\run_phase7_mission.py --mission-id <id>`.

### Diagnostic local (phase 9)

```powershell
.venv\Scripts\python.exe -m app.cli doctor   # lecture seule, aucune réparation
```

`doctor` ouvre la base en mode SQLite `mode=ro` : il signale les missions non
terminales, les incohérences, les clés de tâche dupliquées et les lignes
orphelines, sans jamais modifier le fichier. Le bureau virtuel limite les flux
SSE simultanés (12 par défaut) et renvoie un `503` explicite au-delà.

> Les branches `chore/reconstruct-local-env` (PR #1),
> `docs/post-merge-status` (PR #2) et `docs/branch-cleanup` (PR #3) ont été
> supprimées après leur fusion. Tout nouveau travail part de `main` et passe
> par une pull request.

Précautions :

- Si `git status` montre des modifications locales, les committer ou les
  remiser **avant** de changer de branche.
- `.env` et `.venv` ne sont pas synchronisés par Git : les clés restent locales
  à chaque PC et les dépendances sont à réinstaller.
- Ne pas pousser sur `main` : la fusion se fait par pull request, fusionnée par
  l'agent après vérification (plus de validation humaine depuis le
  10 novembre 2026).
- **GitHub CLI** (`gh` 2.103.3) est installé sur le PC personnel pour créer les
  PR ; l'authentification est stockée dans le keyring Windows. Aucun secret
  n'est documenté ni journalisé.

## Prérequis pour les missions réelles

Le compose de test référence `../../Football/backend` et
`../../Football/frontend`, c'est-à-dire le dépôt `Football`
**voisin** de `football-qa-agents`. Sur le PC personnel, il se trouve en
`C:\Users\MAbdo\Desktop\Football\Football`.

Sans ce dossier, la stack `8002`/`5175` ne peut pas être construite et les
missions réelles sont bloquées. Le compose ne modifie jamais la base réelle :
il crée son propre volume PostgreSQL sur `5434`.

## Stack de test

| Service | URL locale |
|---|---|
| Frontend de test | http://localhost:5175 |
| API de test | http://localhost:8002 |
| PostgreSQL de test | localhost:5434 |
| Documentation API | http://localhost:8002/docs |

La stack utilise `MOCK_FOOTBALL_API=true` pour des tests déterministes.

## Commandes prévues

```powershell
# Créer l'environnement Python (une fois)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# Créer la configuration locale sans secrets
Copy-Item .env.example .env

# Lancer les tests du système QA
.venv\Scripts\python.exe -m pytest

# Installer Chromium (nécessaire uniquement pour l'exécution UI réelle)
.venv\Scripts\python.exe -m playwright install chromium

# Lancer explicitement une mission phase 6 API + UI
.venv\Scripts\python.exe scripts\run_phase6_mission.py

# Régénérer le rapport phase 7 (Allure + Markdown/JSON) d'une mission existante
.venv\Scripts\python.exe scripts\run_phase7_mission.py --mission-id <mission_id>

# Ouvrir le bureau virtuel 2D en lecture seule
.venv\Scripts\python.exe scripts\run_office.py --mission-id <mission_id>

# Démarrer la stack de test
docker compose -f infra/docker-compose.test.yml -p football-qa-test up --build -d --wait

# Vérifier l'état
docker compose -f infra/docker-compose.test.yml -p football-qa-test ps

# Détecter les changements du dépôt cible et proposer un plan (POC, sans exécution)
.venv\Scripts\python.exe scripts\detect_changes.py
.venv\Scripts\python.exe scripts\detect_changes.py --record

# Arrêter la stack de test
docker compose -f infra/docker-compose.test.yml -p football-qa-test down
```

## Détecteur de changements (POC)

`scripts/detect_changes.py` lit le dépôt cible (`CHANGE_REPO_DIR`, par défaut
`..\Football`), récupère `origin/main` par `git fetch` en lecture seule, puis
compare au dernier SHA enregistré dans `workspace/change_state.json` :
commits, fichiers classés par zone (API, UI, docs, CI, infra) et diff OpenAPI
de la stack de test (`/openapi.json`).

Sortie : rapport lisible + **plan de tests proposé** (agents `api_tester`,
`api_automation`, `test_designer`, `ui_automation`) — aucun test n'est exécuté.
Le plan est **déterministe** (sans LLM) et le routage reste stable.
`--record` enregistre le SHA et le snapshot OpenAPI après
validation ; sans cette option, l'état n'est pas modifié. Options : `--repo`,
`--remote`, `--branch`, `--no-fetch`, `--json`.

Côté Telegram, `/changes` affiche les commits, la liste des
**fichiers modifiés** (statut, zone), un **extrait du diff lisible** (bloc
monospace, en-têtes Git masqués), le diff OpenAPI,
la recommandation et le plan. Trois boutons inline : **Synchroniser la stack de
test** (lance
`docker compose -f infra/docker-compose.test.yml -p football-qa-test up --build -d --wait`
puis enregistre `last_sha`, `synced_sha`, le snapshot OpenAPI et la plage
`pending_change`), **Ignorer pour l'instant** (avance seulement `last_sha`, sans
rebuild ; la stack reste signalée en retard et la plage en attente est effacée)
et **📄 Voir le diff complet** (`change:diff:<sha>`, un message par fichier). Un clic dont le SHA ne
correspond plus à la révision courante est refusé.

Retour immédiat : `/changes` envoie d'abord « ⏳ Analyse des changements en
cours… » puis l'aperçu ; le message d'attente est édité avec le **temps
écoulé** et l'avancement des missions (`étape 2/5 (40 %)`). Les commandes sont
déclarées auprès de Telegram (`setMyCommands`) : taper `/` affiche la liste.
Le **texte libre est désactivé** : toute phrase hors commande reçoit un refus
explicite et ne crée aucune mission.

État local (`workspace/change_state.json`) : `last_sha` (référence de
comparaison), `synced_sha` (dernière stack réellement reconstruite), `openapi`
(snapshot) et `pending_change` (plage de changements synchronisés à tester via
`/testchange`, avec drapeaux `api` / `ui`). Aucune action n'est déclenchée sans
clic ou commande explicite.

## Telegram

Le bot fonctionne uniquement en polling, sur **commande explicite** d'un
utilisateur présent dans l'allowlist. Aucun scheduler ni mission automatique.
Le texte libre est désactivé.

```powershell
# Démarrer le bot après avoir renseigné TELEGRAM_BOT_TOKEN dans .env
.venv\Scripts\python.exe -m app.telegram.gateway
```

| Commande | Rôle |
|---|---|
| `/start` | Présentation et rappel des commandes |
| `/help` | Aide |
| `/changes` | Aperçu des changements (commits, fichiers, extrait du diff lisible, OpenAPI, plan) + boutons Synchroniser / Ignorer / Voir le diff complet |
| `/testchange` | Teste uniquement les changements synchronisés en attente (API, UI ou les deux) ; refuse si la stack est en retard |
| `/testanalyst` | Mission QA Analyst (analyse et stratégie) |
| `/testdesign` | Mission Test Designer (conception des cas) |
| `/testapi` | Mission API : API Tester + API Automation |
| `/testui` | Mission UI : UI Automation (Playwright) |
| `/testall` | Campagne complète API + UI |
| `/testdevops` | Prépare la branche/PR DevOps — **`/approve <id>` obligatoire** |
| `/testreport [mission_id]` | Affiche le dernier rapport ou celui d'une mission |
| `/status <mission_id>` | Statut, tâches et dernier événement |
| `/missions` | Missions récentes |
| `/approve <mission_id>` | Approbation explicite puis exécution |
| `/stop <mission_id>` | Demande d'annulation |
| Texte libre | **Désactivé** : refus explicite, aucune mission créée |

Les commandes `/testanalyst`, `/testdesign`, `/testapi`, `/testui` et
`/testall` s'exécutent directement sur la stack de test isolée (commande
explicite = intention). Seul `/testdevops` attend `/approve`. Chaque mission
conserve son périmètre `scope` dans SQLite (`analyst`, `design`, `api`, `ui`,
`devops`, `all`).

Validation **en réel** (10 novembre 2026, bot `@Quaresma_QA_bot`, sans
`409 Conflict`) :

- `/start`, `/help`, `/status <id>`, `/missions`, `/approve <id>`,
  `/stop <id>` répondent conformément ;
- un texte libre a créé **et exécuté** une mission réelle :
  `8c568cce0ef4`, 6/6 tâches, 21/21 sondes, 27/27 tests API,
  11/11 scénarios UI, **0 anomalie** ;
- une instruction sensible (`… dans Jira`, mission `8d7a1f40274d`) est restée
  à `created` sans exécution jusqu'à `/approve` ;
- `/stop c5d08e7742e2` a annulé la mission, et une approbation tardive ne l'a
  pas relancée (`cancelled`) ;
- aucun scheduler, aucun `JobQueue`, aucun `409` ; logs locaux dans `logs/`
  (ignoré par Git) avec le jeton masqué (`[redacted]`).

Détail : `reports/phase-4-telegram.md`. Reste à rejouer : le refus d'un
**compte non autorisé** (« Accès refusé. »), faute de second compte pendant la
session.

> **Sécurité** : pendant ce test, `httpx` a journalisé l'URL de l'API Bot, donc
> le jeton est apparu en clair dans le log local. Le log a été purgé et un
> `SecretRedactionFilter` masque désormais le jeton (`[redacted]`) dans tous les
> logs ; `logs/` est ignoré par Git. Par précaution, il est recommandé de
> régénérer le jeton via BotFather et de mettre à jour `.env` sans l'afficher.

### Retour d'attente

Une mission peut durer plusieurs minutes. Le bot ne reste donc jamais muet :

1. **réponse immédiate** : `Mission <id> créée. ⏳ Exécution en cours…`
   (commande `/test…` ou `/testchange`) ou `Mission <id> approuvée. ⏳ Exécution en cours…` (`/approve`) ;
2. **indicateur « en train d'écrire »** renvoyé toutes les 4 s pendant toute
   l'exécution ;
3. **résultat final** dans le même fil, avec le statut, la **durée réelle** et
   le chemin du rapport.

Aucun message supplémentaire n'est nécessaire : l'utilisateur n'a rien à
renvoyer. Les commandes rapides (`/start`, `/help`, `/status`, `/missions`) et
les missions en attente d'approbation répondent immédiatement.

Validé en réel le 10 novembre 2026 (mission `98943bcedbdd`, 83 s) : message
d'attente immédiat, 21 `sendChatAction` pendant l'exécution, réponse finale
avec durée, 0 erreur.

Les secrets restent dans `.env`, ignoré par Git. Ne jamais coller un secret dans
une conversation ou un rapport.

## Agents réels (phase 5)

Les agents 1 à 3 disposent d'une implémentation réelle, activée par
`REAL_AGENTS_ENABLED=true` :

- **QA Analyst** et **Test Designer** : analyse et conception
  **déterministes** (Gemini est désactivé).
- **API Tester** : analyse de l'OpenAPI réel, génération de la collection
  Postman et exécution de sondes HTTP réelles.

Aucun appel LLM n'est effectué ; `GEMINI_API_KEY` et `LLM_MODEL` ne sont plus
utilisés.

Les sondes sont strictement limitées à la stack de test locale
(`http://localhost:8002`). Toute autre cible, notamment l'application réelle
sur `8001`, est refusée avant la moindre requête. Les preuves et les anomalies
reproductibles sont écrites dans `workspace/missions/<mission_id>/api/`.

```powershell
# Lancer explicitement une mission phase 5 sur la stack de test
.venv\Scripts\python.exe scripts\run_phase5_mission.py

# Exécuter toute la suite de tests du système
.venv\Scripts\python.exe -m pytest
```

Résultat de référence : mission `b745b4a199b7`, 21/21 sondes réussies,
0 anomalie. Voir `reports/phase-5-agents-1-3.md`.

## Automatisation API et UI (phase 6)

Les agents 4 et 5 sont réels et activés par `REAL_AGENTS_ENABLED=true` :

- **API Automation** : génère une suite pytest à partir des GET sûrs de la
  collection Postman et des preuves de la phase 5, l'exécute sur
  `http://localhost:8002`, puis produit un rapport JUnit, un journal expurgé,
  un JSON et un Markdown.
- **UI Automation** : génère et exécute des scénarios Playwright/Chromium sur
  `http://localhost:5175`, avec préflight du frontend **et** de l'API, résultats
  JSON, rapport Markdown et captures en cas d'échec.

Garde-fous :

- cible API limitée à `localhost:8002`, cible UI limitée à `localhost:5175` ;
- l'application réelle (`8001`/`5174`) est refusée avant toute requête ;
- cible ou navigateur indisponible ⇒ statut `blocked`, **aucune anomalie** ;
- aucune preuve d'une exécution précédente n'est réutilisée.

Le reporter lit désormais les preuves des phases 5 et 6 et n'agrège que les
anomalies réellement présentes.

```powershell
# Installer Chromium puis lancer une mission phase 6 explicite
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe scripts\run_phase6_mission.py
```

Validation **en réel** (10 novembre 2026, mission `7e30889c18cd`) :

| Vérification | Résultat |
|---|---|
| Sondes API (phase 5) | 21/21, 0 anomalie |
| Tests pytest API générés | 27/27, 0 échec |
| Scénarios Playwright | 11/11, 0 échec |
| Anomalies applicatives | 0 |

Suite du système : **161 tests passent**. Voir `reports/phase-6-agents-4-5.md`
et `PROJECT_CONTEXT.md` pour le détail des correctifs de cette validation
(littéraux Python dans la suite générée, scénario de connexion, identifiant
Postman stable).

## DevOps et reporting Allure (phase 7)

Les agents 6 et 7 disposent d'une implémentation réelle :

- **DevOps** (`devops`) : recense les suites générées de la mission, crée une
  branche dédiée `qa/promotion-<mission>`, y commit les fichiers
  `test_api_suite.py` et `run_ui_checks.py` (avec un manifeste
  `promotion.json`), pousse la branche puis ouvre une pull request. Il ne
  pousse **jamais** sur `main`, ne force jamais un push et ne fusionne aucune
  PR.
- **QA Reporter** (`qa_reporter`) : agrège les preuves des phases 5 et 6,
  produit un rapport Markdown enrichi (synthèse globale, anomalies), une
  synthèse JSON (`reports/missions/<id>.json`) et des résultats **Allure 2**
  standards (`reports/allure-results/<id>/`).

Garde-fous DevOps :

- mode **préparation** par défaut : aucune copie, aucun commit, aucun push,
  aucune PR sans `DEVOPS_PUBLISH_ENABLED=true` ;
- toute instruction Git/PR est classée sensible par le planificateur et exige
  `/approve` (ou une approbation explicite) ;
- arbre de travail non propre, branche déjà existante, dépôt absent, `git` ou
  `gh` en échec ⇒ statut bloqué, sans anomalie applicative ;
- aucune fusion automatique : la PR reste à vérifier via la CI.

Configuration associée (voir `.env.example`) : `DEVOPS_PUBLISH_ENABLED` (mode
publication), `DEVOPS_REMOTE`, `DEVOPS_BASE_BRANCH`, `DEVOPS_REPO_DIR`,
`DEVOPS_TIMEOUT_SECONDS` et `ALLURE_RESULTS_DIR`.

```powershell
# Mode préparation (aucune opération distante)
.venv\Scripts\python.exe scripts\run_phase7_mission.py --mission-id <mission_id>

# Publication réelle : exige DEVOPS_PUBLISH_ENABLED=true dans .env
# puis la confirmation explicite --publish
.venv\Scripts\python.exe scripts\run_phase7_mission.py --mission-id <mission_id> --publish
```

Validation réelle (11 novembre 2026) sur la mission de référence
`7e30889c18cd` :

| Vérification | Résultat |
|---|---|
| Résultats Allure 2 générés | **59** (21 sondes + 27 API + 11 UI) |
| Réussis / échecs / ignorés | 59 / 0 / 0 |
| Anomalies | 0 |
| Rendu HTML Allure CLI 2.46.2 | généré sans erreur |
| Promotion DevOps | `planned` — branche `qa/promotion-7e30889c18cd`, aucune opération distante |

La CLI Allure est **optionnelle** et gratuite : les résultats JSON sont
autonomes. Pour le rendu HTML :

```powershell
allure serve reports\allure-results\<mission_id>
```

## Bureau virtuel 2D (phase 8)

Le dossier `office/` contient un frontend statique (HTML/CSS/JS, **aucun build**)
servi par un petit serveur HTTP local en bibliothèque standard. Le bureau est
strictement **en lecture seule** : il lit le store SQLite des missions, ne crée
aucune mission et n'écrit aucune preuve.

```powershell
# Afficher la mission la plus récente
.venv\Scripts\python.exe scripts\run_office.py

# Afficher une mission précise
.venv\Scripts\python.exe scripts\run_office.py --mission-id <mission_id>

# Ouvrir automatiquement le navigateur (facultatif)
.venv\Scripts\python.exe scripts\run_office.py --open
```

- **Huit personnages distincts** — Manager QA, QA Analyst, Test Designer,
  API Tester, API Automation, UI Automation, DevOps et QA Reporter — répartis
  en six départements autour d'un Manager central.
- **Événements réels uniquement** : le flux SSE (`/events`) combine
  l'`EventBus` en mémoire et le journal SQLite avec déduplication. L'état, les
  statuts, les bulles et l'activité proviennent des missions, tâches et
  événements réellement enregistrés. Aucun événement décoratif n'est généré.
- **Passations réelles** : un personnage ne quitte son poste que si une tâche
  dépend d'une tâche **terminée** portée par un autre agent (`depends_on`), puis
  revient à son poste. Aucun déplacement aléatoire.
- **Fiche agent** : un clic sur un personnage (ou la liste « Agents ») ouvre le
  rôle, le département, la tâche courante, les tâches, le dernier résultat et
  l'historique d'événements.
- **Vues** : Bureau, Missions, Agents et Rapports.
  - **Bureau** : périmètre de la mission, étape en cours, **temps écoulé**,
    et carte des **changements en attente** (`pending_change`).
  - **Missions** : filtres (Toutes / En cours / Terminées / Échec-annulée) et
    bouton **Dernière** pour suivre la mission la plus récente.
  - **Rapports** : **aperçu HTML du rapport Markdown** directement dans le
    panneau, bouton **Ouvrir dans un onglet** (`/report/<id>`) et copie des
    chemins.
  - **Plein écran** : bouton dédié dans la barre de la scène (navigateur).
- **Image live Telegram** : pendant `/testapi`, `/testui`, `/testall`,
  `/testchange`, `/testanalyst`, `/testdesign` et `/approve`, le bot envoie une
  capture du bureau puis remplace la photo toutes les **2,5 s** (JPEG, légende
  avec étape, %, temps écoulé). Le navigateur headless est réutilisé pour la
  durée de la mission ; le serveur du bureau est démarré automatiquement sur la
  boucle locale s'il ne tourne pas déjà. Réglages : `OFFICE_LIVE_IMAGE=true`,
  `OFFICE_IMAGE_INTERVAL_SECONDS=2.5`. En cas d'échec (Playwright, Telegram),
  le message texte de progression reste seul et la mission n'est pas bloquée.
- **Fin de mission** : le résultat Telegram n'affiche plus le chemin `.md`
  cliquable (bloc `<code>`) et propose **Ouvrir le rapport** vers
  `http://127.0.0.1:5180/report/<id>`.
- **Sobriété** : une seule bulle par agent, quatre au maximum, animations
  limitées et aucune ressource externe. Sans mission, les huit agents restent
  disponibles et silencieux ; une veille de 5 s charge la mission dès qu'elle
  apparaît.
- **Sécurité** : écoute uniquement sur `127.0.0.1` (`localhost`/`::1`), refus
  de toute autre interface, protection contre la traversée de chemins, en-têtes
  de sécurité et CSP sans ressource distante. Aucun secret n'est exposé.
- **Lien depuis Telegram** : à la création d'une mission (et lors d'un
  `/approve`), le bot renvoie
  `http://127.0.0.1:5180/?mission_id=<id>`. Le lien n'est cliquable que sur le
  PC qui héberge le bureau, puisque celui-ci n'écoute pas sur le réseau. La
  base du lien se règle avec `OFFICE_URL` (`http://127.0.0.1:5180` par défaut).
  Une page du bureau suit **une seule mission** : pour une nouvelle mission,
  ouvrir le lien renvoyé (ou recharger la page une fois la mission créée).

Endpoints locaux :

| Route | Rôle |
|---|---|
| `/` | Bureau isométrique |
| `/api/state?mission_id=<id>` | Instantané complet (mission, scope, agents, tâches, événements, Allure, `pending_change`) |
| `/api/missions` | Missions récentes |
| `/api/report?mission_id=<id>` | Rapport Markdown rendu en HTML (JSON, expurgé des secrets) |
| `/report/<mission_id>` | Page HTML lisible du rapport Markdown |
| `/events?mission_id=<id>` | Flux SSE `snapshot` + `office` |

Garanties vérifiées par `tests/test_office.py` : les dépendances réelles
produisent les seules passations affichées, le flux déduplique les événements,
le frontend ne contient ni `Math.random`, ni `setInterval`, ni URL externe, et
les événements de tâche portent bien leur `key`.

## Sécurité et garanties (phase 9)

Les garanties ci-dessous sont vérifiées par les tests (`tests/test_security.py`,
`tests/test_office_security.py`, `tests/test_store_robustness.py`,
`tests/test_phase7_agents.py`) et détaillées dans
`reports/phase-9-hardening.md`.

- **Secrets** : aucun secret dans les logs, rapports, artefacts Allure,
  `/api/state` ou le SSE. Les valeurs connues sont remplacées par
  `[redacted]` au moment de la sérialisation ; les tests utilisent uniquement
  une sentinelle factice.
- **Identifiants et chemins** : barrière unique `app/security.py`
  (`validate_mission_id`, `validate_git_ref`, `ensure_within`). Toute écriture
  reste confinée au dossier de mission.
- **Réseau** : API/UI limitées à `localhost:8002` / `localhost:5175` ; le
  bureau et son flux SSE écoutent uniquement la boucle locale. Aucune ressource
  distante dans le frontend.
- **Bureau** : 12 flux SSE simultanés au maximum (`503` au-delà), timeout
  d'écriture, en-têtes de sécurité sur toutes les réponses, `405` pour les
  méthodes autres que `GET`.
- **Persistance** : SQLite en WAL, `busy_timeout=5000`, retry borné, erreur
  explicite si la base est corrompue, lecture seule pour le diagnostic.
- **Reprise** : une mission `running` interrompue reprend sans dupliquer les
  tâches ni régénérer le rapport.
- **Git** : commandes en listes, sans shell, sans `--force`, jamais de push sur
  `main`, jamais de fusion automatique ; publication DevOps opt-in.
- **Pilotage** : aucun scheduler, aucune mission automatique, aucune action
  destructive sans approbation explicite.

### Dépannage rapide

| Symptôme | Cause probable | Action |
|---|---|---|
| `StorageError` « base illisible ou corrompue » | fichier SQLite endommagé | sauvegarder `workspace/missions.db`, restaurer une copie ; `doctor` ne répare jamais |
| base verrouillée | écriture concurrente | attendre ; WAL + retry absorbent les verrous courts |
| `503` sur `/events` | plus de 12 onglets SSE | fermer un onglet |
| `405` sur une route | méthode autre que `GET` | utiliser `GET` |
| `ruff` échoue en local | outil absent | `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt` |
| `All checks passed` mais tests lents | `REAL_AGENTS_ENABLED=true` | les tests forcent le repli hors ligne |
| publication DevOps `blocked` | arbre non propre, branche existante ou ref invalide | corriger puis relancer |
| log volumineux | pas de rotation automatique | arrêter le gateway, archiver puis vider `logs/telegram-gateway.log` |

## État d'avancement

- [x] Environnement local complet sur le PC personnel — Python 3.12.10, `.venv`, `.env` avec clés, Chromium, stack de test, **161 tests passent**
- [x] Journal des modifications `CHANGELOG.md` et règle de mise à jour documentaire
- [x] Phase 1 — baseline de l'application existante
- [x] Phase 2 — stack de test isolée
- [x] Phase 3 — socle du Manager
- [x] Phase 4 — connexion Telegram (code **et test réel** le 10 novembre 2026 : commandes validées, mission `8c568cce0ef4` à 0 anomalie, approbation et annulation vérifiées, aucun scheduler, retour d'attente immédiat + indicateur d'activité)
- [x] Phase 5 — agents 1 à 3
- [x] Phase 6 — agents 4 et 5 (code + validation hors ligne **et** exécution réelle : 27/27 API, 11/11 UI, 0 anomalie)
- [x] Phase 7 — agents 6 et 7 (DevOps branche + PR sécurisée, reporting Allure/Markdown/JSON, **90 tests passent**)
- [x] Phase 8 — bureau virtuel 2D (open space isométrique, 8 personnages, SSE réel, fiche agent, passations dérivées des dépendances, **103 tests passent**)
- [x] Phase 9 — durcissement — **terminée le 13 novembre 2026**. J0 : baseline **103 passed** et tests rouges R1–R4. J1 : barrière `app.security` (identifiants, chemins, références Git), rédaction des secrets dans le bureau, les rapports et Allure, garde-fous DevOps testés. J2 : SQLite WAL + `busy_timeout` + retry borné, reprise idempotente du graphe, limite SSE et en-têtes de sécurité, commande `doctor` en lecture seule. J3 : `ruff` en CI, version `0.9.0`, cohérence documentaire testée. J4 : rapport `reports/phase-9-hardening.md`, runbook, checklist sécurité et rapport de phase 8 ; **161 tests passent**.
