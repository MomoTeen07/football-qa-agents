# Football QA Agents

**Système multi-agents qui planifie, exécute et documente des missions de test sur une application cible.**

[![Tests](https://github.com/MomoTeen07/football-qa-agents/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/MomoTeen07/football-qa-agents/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-orchestration-1C3C3C?logo=langchain&logoColor=white)
![Licence](https://img.shields.io/badge/Licence-MIT-3DA639)

> **Statut : 0.13.0 — fonctionnel et durci, utilisé en local.**
> Les 9 phases de construction sont terminées ; le détecteur de changements
> (0.10.0), les commandes Telegram explicites par agent (0.11.0), la
> lisibilité Telegram (0.12.0 : autocomplétion, progression, diff lisible,
> Gemini désactivé) et le bureau virtuel enrichi avec image live Telegram
> (0.13.0) sont disponibles. Le système n'est pas déployé publiquement et
> nécessite un environnement local (voir **Limites**).
> Points ouverts : [`docs/ROADMAP.md`](docs/ROADMAP.md).

---

## En 30 secondes

Une **commande Telegram explicite** (ex. `/testapi`, `/testui`, `/testall`,
`/testchange`) devient une **mission de test** :
planification → analyse de l'API cible → conception des cas → exécution API et UI →
rapport Markdown, JSON et résultats Allure. Le texte libre est désactivé.

Rien n'est périodique ni automatique : **aucun scheduler**, aucune mission ne part sans
déclenchement explicite, et toute action sensible (Git, PR, publication) exige une approbation.

## Architecture

```mermaid
flowchart LR
  TG[Telegram] --> M[Manager QA]
  M --> PL[Planificateur]
  PL --> AN[QA Analyst]
  PL --> TD[Test Designer]
  AN --> AT[API Tester]
  TD --> AA[API Automation]
  TD --> UI[UI Automation]
  AA --> SUT[("Stack de test isolée<br/>8002 / 5175")]
  AT --> SUT
  UI --> SUT
  AA --> REP[QA Reporter]
  AT --> REP
  UI --> REP
  AA --> DV[DevOps]
  DV --> REP
  REP --> OUT["Rapports<br/>Markdown · JSON · Allure"]
```

Vue simplifiée : 7 agents spécialisés autour d'un manager. Le code de chaque agent est dans
[`app/agents/`](app/agents/), l'orchestration dans [`app/orchestrator/`](app/orchestrator/).

## Ce qui est réellement vérifié

- **242 tests** couvrent l'orchestrateur lui-même — store SQLite, reprise après interruption,
  sécurité, bureau virtuel, agents, détecteur de changements, commandes Telegram, cohérence documentaire. Ce chiffre ne décrit **pas** les
  tests générés pour l'application cible.
- **CI** : `ruff check` puis `pytest` sur chaque pull request et sur `main`, Python 3.12,
  sans clé et sans réseau.
- **Isolation** : la mission cible uniquement la stack de test (`localhost:8002` / `localhost:5175`).
  Toute autre cible est refusée avant la première requête ; la base réelle n'est jamais écrite.
- **Sécurité** : barrière unique [`app/security.py`](app/security.py) (identifiants, chemins,
  références Git), rédaction des secrets à la sérialisation, en-têtes de sécurité et CSP,
  limite de flux SSE, SQLite en WAL avec reprise bornée.
- **Preuves** : chaque mission écrit ses artefacts dans `workspace/missions/<id>/`, agrégés par
  le reporter en rapport Markdown, synthèse JSON et résultats Allure 2.
- **Bureau virtuel 2D** : visualisation en lecture seule des agents, tâches et événements réels
  ([`office/`](office/)), servie uniquement sur la boucle locale. Il affiche le
  périmètre et les changements en attente, l'étape et le temps écoulé, un
  aperçu des rapports Markdown, un filtre des missions et un mode plein écran.
  Pendant les commandes `/test…`, Telegram reçoit une **image live** du bureau
  (rafraîchie toutes les 2,5 s) sans aucune exposition réseau.
- **Rapports lisibles** : `/report/<mission_id>` et `/api/report` servent le
  rapport Markdown rendu en HTML local, expurgé des secrets. Dans Telegram, le
  chemin local n'est plus cliquable (bloc code) et un lien « Ouvrir le rapport »
  ouvre cette page locale.

## Lancer

Prérequis : Python 3.12, Docker, et l'application cible présente localement (voir **Limites**).

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env

# suite de tests du système
.venv\Scripts\python.exe -m pytest

# stack de test isolée (8002 / 5175 / 5434)
docker compose -f infra/docker-compose.test.yml -p football-qa-test up --build -d --wait
```

Commandes détaillées, configuration Telegram, missions par phase et
dépannage : [`docs/GUIDE.md`](docs/GUIDE.md).

## Détecteur de changements (POC)

Commande explicite qui compare le dépôt cible à la dernière référence enregistrée
et propose un plan de tests, sans l'exécuter :

```powershell
.venv\Scripts\python.exe scripts\detect_changes.py            # affiche le plan, ne modifie rien
.venv\Scripts\python.exe scripts\detect_changes.py --record   # mémorise SHA + OpenAPI après validation
```

- Lecture seule sur le dépôt cible (`git fetch` sans modification de l'arbre).
- N'exécute aucun test et ne crée aucune mission automatique.
- Plan déterministe (zones API/UI + diff OpenAPI), sans LLM.
- Côté Telegram : `/changes` affiche commits, **fichiers
  modifiés**, **extrait du diff lisible** (bloc monospace, en-têtes Git
  masqués), diff OpenAPI, recommandation et plan,
  avec les boutons **Synchroniser la stack de test**, **Ignorer pour l'instant**
  et **📄 Voir le diff complet** (un message par fichier).
- Après synchronisation, `/testchange` teste uniquement les changements
  détectés (API, UI ou les deux) ; `/testapi`, `/testui`, `/testall`,
  `/testanalyst`, `/testdesign`, `/testreport` et `/testdevops` ciblent chaque
  agent. Le texte libre est désactivé et ne crée aucune mission.
- Retour immédiat : `/changes` envoie d'abord « ⏳ Analyse des changements en
  cours… » puis l'aperçu. Les messages d'attente sont édités avec le **temps
  écoulé** et, pour une mission, l'**étape en cours** (`étape 2/5 (40 %)`).
  Une commande inconnue proche est suggérée (`/changez` → `/changes`).
- Les commandes sont déclarées auprès de Telegram (`setMyCommands`) : taper
  `/` affiche la liste des commandes disponibles.
- Pendant `/testapi`, `/testui`, `/testall`, `/testchange`, `/testanalyst`,
  `/testdesign` et `/approve`, le bot envoie une **photo du bureau virtuel** et
  la remplace toutes les **2,5 s** (légende : étape, %, temps écoulé). Réglable
  avec `OFFICE_IMAGE_INTERVAL_SECONDS` ; désactivable avec
  `OFFICE_LIVE_IMAGE=false`. En cas d'échec, le message texte de progression
  reste seul et la mission continue.

## Commandes Telegram

| Commande | Rôle |
|---|---|
| `/changes` | Aperçu des changements (fichiers + extrait du diff + OpenAPI) et boutons Synchroniser / Ignorer / Voir le diff complet |
| `/testchange` | Teste uniquement les changements synchronisés en attente (API, UI ou les deux) |
| `/testanalyst`, `/testdesign` | QA Analyst / Test Designer |
| `/testapi` | API Tester + API Automation (s'exécute directement) |
| `/testui` | UI Automation Playwright (s'exécute directement) |
| `/testall` | Campagne complète API + UI |
| `/testdevops` | Prépare la branche/PR DevOps ; `/approve <id>` obligatoire |
| `/testreport [mission_id]` | Affiche le dernier rapport (ou celui d'une mission) |
| `/missions`, `/status <id>`, `/approve <id>`, `/stop <id>` | Suivi et contrôle des missions |
| `/testreport [mission_id]` | Rapport Markdown en texte ; le lien « Ouvrir le rapport » ouvre le rendu HTML local |

Le **texte libre est désactivé** : un message hors commande reçoit un refus
explicite et ne crée aucune mission.

## Structure

```text
app/          manager, planificateur, agents, outils, sécurité
app/llm/      ancien client LLM (désactivé, conservé pour référence)
app/tools/    sondes API, suites générées, Allure, DevOps, détecteur de changements
office/       bureau virtuel 2D (HTML/CSS/JS, sans build)
infra/        stack Docker de test isolée
scripts/      lancement des missions par phase
tests/        tests du système multi-agents
workspace/    espaces de travail par mission
```

## Documentation

| Document | Contenu |
| --- | --- |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | état d'avancement et points ouverts |
| [`docs/GUIDE.md`](docs/GUIDE.md) | guide complet : principes, configuration, commandes, Telegram, phases, dépannage |
| [`CHANGELOG.md`](CHANGELOG.md) | historique daté des modifications |
| [`PROJECT_CONTEXT.md`](PROJECT_CONTEXT.md) | notes de reprise détaillées |

## Limites

- **Non reproductible en l'état** : `infra/docker-compose.test.yml` construit l'application cible
  depuis un dossier voisin (`../../Football`), absent du dépôt public. C'est le premier point
  de la feuille de route.
- Le système est conçu pour un **usage local mono-utilisateur**, pas pour un déploiement partagé.
- **Aucun LLM** : Gemini est désactivé ; toutes les analyses et tous les plans
  sont déterministes et fonctionnent hors ligne, sans clé.
- L'application cible utilisée pendant le développement est [`football-qa`](https://github.com/MomoTeen07/football-qa).

## Licence

[MIT](LICENSE).
