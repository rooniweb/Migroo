# Migroo — Assistant RAG documentaire pour Sonatel

Moteur de recherche et de réponse sur les documents de l'entreprise et de chaque
collaborateur. Composant « Agent RAG » d'un programme de copilote IA interne.

**Ce que fait Migroo aujourd'hui :**

- Indexe une **base de connaissances commune** + les **répertoires personnels** de chaque utilisateur
- Répond en langage naturel avec des **citations cliquables** vers les documents sources
- Indique **où retrouver l'information** dans le document (`p. 3`, `§ 12-15`, `l. 40-52`)
- **Cloisonne les données** : les documents personnels d'un utilisateur ne sont jamais visibles par les autres
- Expose une **interface web** (style Perplexity, charte Sonatel) et une **console d'administration**

> 🔒 Les documents ne sont jamais envoyés à un service tiers. Seuls les extraits
> pertinents (quelques centaines de mots) partent vers le LLM au moment de
> répondre. L'indexation et la recherche sont entièrement locales.

---

## Architecture

```
    ┌──────────────────────────┐   ┌─────────────────────────────────┐
    │  Base commune            │   │  Répertoires personnels         │
    │  knowledge_base/         │   │  (par utilisateur, privés)      │
    │  owner = "global"        │   │  owner = "<login>"              │
    └────────────┬─────────────┘   └────────────┬────────────────────┘
                 └───────────────┬──────────────┘
                                 │
              ┌──────────────────▼───────────────────┐
              │  Ingest : parse (PDF/DOCX/MD/TXT)    │
              │  + carte de localisation (page/§/l.) │
              │  chunk hiérarchique parent 2048 /    │
              │  enfant 512, overlap 50              │
              └──────────────────┬───────────────────┘
                                 │
              ┌──────────────────▼───────────────────┐
              │  Embedder : sentence-transformers    │
              │  (all-MiniLM-L6-v2, 384d, local CPU) │
              └──────────────────┬───────────────────┘
                                 │
              ┌──────────────────▼───────────────────┐
              │  Qdrant (serveur Docker ou embedded) │
              │  + index BM25 en mémoire             │
              └──────────────────┬───────────────────┘
                                 │ requête + filtre owner
              ┌──────────────────▼───────────────────┐
              │  HybridRetriever                     │
              │  dense + BM25 → fusion RRF → parents │
              └──────────────────┬───────────────────┘
                                 │ top-K extraits
              ┌──────────────────▼───────────────────┐
              │  LLM (OpenAI / Groq / Claude /       │
              │       Gemini / Ollama)               │
              └──────────────────┬───────────────────┘
                                 │
                    Réponse + citations + emplacements
```

**Le filtre `owner` est la garantie de confidentialité** : la recherche ne
retourne que les chunks `global` et ceux de l'utilisateur connecté. Un document
personnel ne peut pas remonter dans la réponse d'un autre utilisateur, quelle
que soit la question posée.

Diagramme détaillé : [`docs/architecture.excalidraw`](docs/architecture.excalidraw) (ouvrir sur excalidraw.com).

---

## Stack

| Couche | Choix |
|---|---|
| Parsing | `pypdf` (PDF), `python-docx` (Word), texte brut (MD/TXT) |
| Localisation | page (PDF), paragraphe (DOCX), ligne (TXT/MD) |
| Embeddings | `sentence-transformers` — `all-MiniLM-L6-v2` (384d, CPU, offline) |
| Vector store | Qdrant — serveur Docker (multi-utilisateurs) ou embedded (solo) |
| Retrieval | Hybride : dense + BM25 + Reciprocal Rank Fusion, filtré par `owner` |
| LLM | Multi-provider : **OpenAI** (actif), Groq, Claude, Gemini, Ollama |
| Backend web | FastAPI + SSE (streaming token par token) |
| Frontend | JS vanilla, police Inter, charte Sonatel — sans build ni dépendance |
| Authentification | `users.yaml` + PBKDF2 + sessions par jeton |
| CLI | Click + Rich |
| Observabilité | Phoenix (Arize), optionnelle |

---

## 🚀 Démarrage rapide

### 1. Prérequis

- **Python 3.11+** (3.13 testé)
- **Docker** (pour Qdrant en mode serveur — requis en multi-utilisateurs)
- **Une clé API LLM** (OpenAI, ou Groq pour du gratuit)

### 2. Installation

```powershell
git clone <repo>
cd migroo-local
python -m venv .myenv
.myenv\Scripts\activate          # Windows
# source .myenv/bin/activate     # Linux/Mac
pip install -r requirements.txt
```

### 3. Configuration

```powershell
copy config.example.yaml config.yaml
copy users.yaml.example users.yaml
```

Crée un fichier `.env` à la racine avec ta clé :
```
OPENAI_API_KEY=sk-...
```

Édite `users.yaml` pour déclarer les comptes (voir *Utilisateurs* plus bas).

### 4. Lancer Qdrant

```powershell
docker volume create migroo_qdrant_data
docker run -d --name migroo-qdrant --restart unless-stopped `
  -p 6333:6333 -v migroo_qdrant_data:/qdrant/storage qdrant/qdrant
```

> ⚠️ Utiliser un **volume Docker nommé**, pas un dossier Windows monté :
> Qdrant échoue sinon sur les suppressions de collection (permission denied).

### 5. Déposer les documents et indexer

Place les documents communs dans `knowledge_base/`, puis :

```powershell
python -m src.cli index --reset
```

⏳ Premier lancement : 20-30 s de chargement du modèle, puis ~1 s par document.

### 6. Lancer l'application

```powershell
python run_api.py
```

→ ouvre **http://127.0.0.1:8000**

Pour rendre l'application accessible aux autres postes du réseau :
```powershell
python run_api.py --host 0.0.0.0 --port 8000
```

---

## 👥 Utilisateurs et confidentialité

### Déclarer les comptes

Les comptes vivent dans `users.yaml` (**gitignoré**, ne quitte jamais la machine) :

```yaml
users:
  - login: jdupont
    prenom: Arona
    nom: BEN
    password: "mot-de-passe-initial"   # hashé au 1er démarrage
    role: admin                        # admin | user
    sources: []                        # répertoires personnels
```

Au premier démarrage du serveur, les mots de passe en clair sont **hashés en
PBKDF2-SHA256** et le fichier est réécrit sans le clair. Redémarre l'API après
toute modification du fichier.

> Si `users.yaml` est absent, l'application démarre en **mode solo** : aucune
> authentification, tous les documents sont visibles. Pratique pour un poste
> individuel ou une démo.

### Les deux espaces documentaires

| Espace | Qui l'alimente | Qui le voit |
|---|---|---|
| **Base commune** (`knowledge_base/`) | L'administrateur, via `cli index` ou la console d'admin | Tous les utilisateurs |
| **Répertoires personnels** | Chaque utilisateur, depuis ⚙ Paramètres | **Lui seul** |

Un utilisateur ajoute un répertoire personnel dans **⚙ Paramètres → Mes
répertoires personnels** : il colle un chemin, l'indexation démarre en arrière-plan
avec suivi de progression, et ses documents deviennent interrogeables — pour lui
uniquement.

### Console d'administration

Bouton 🛠 (visible uniquement pour le rôle `admin`) :
- répartition des chunks par espace (base commune / par utilisateur)
- liste des comptes, rôles, nombre de répertoires personnels
- configuration complète de la pipeline (embedder, LLM, retrieval, chunking)
- **ré-indexation de la base commune** sans toucher aux documents personnels

---

## 🖥️ Interface web

- **Fil de discussion continu** — les questions de suivi gardent le contexte ;
  un nouveau fil ne démarre que via « Nouvelle question »
- **Réponse streamée** token par token
- **Citations** : les marqueurs `[1] [2]` du modèle deviennent des pastilles
  cliquables nommées, qui mettent en évidence la source correspondante
- **Emplacements** : chaque source indique où retrouver le passage (`§ 12-15`)
- **Bouton Ouvrir** : ouvre le document dans l'explorateur de fichiers
- **Historique** persistant, groupé par période
- **Panneaux repliables** — le chat s'élargit quand on les replie
- **Transparence pipeline** : latences et nombre de candidats dense / BM25 / RRF

Une ancienne interface **Streamlit** subsiste pour le débogage :
```powershell
python run_demo.py
```
> En mode Qdrant embedded, ne jamais lancer Streamlit **et** l'API en même temps :
> un seul processus peut ouvrir le dossier de données. En mode serveur, pas de conflit.

---

## Configuration LLM

Dans `config.yaml`, section `llm:` :

| Provider | Clé `.env` | Modèle | Coût |
|---|---|---|---|
| **OpenAI** ⭐ (actif) | `OPENAI_API_KEY` | `gpt-5.6-luna` | Payant (faible) |
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b` | Gratuit |
| Anthropic | `ANTHROPIC_API_KEY` | `claude-haiku-4-5-20251001` | Payant |
| Gemini | `GEMINI_API_KEY` | `gemini-1.5-flash` | Gratuit (quota) |
| Ollama (local) | — | `qwen2.5:14b` | Gratuit, hors ligne |

> **`temperature`** : mettre `null` pour les modèles de raisonnement (famille
> gpt-5, o1/o3) qui n'acceptent que leur valeur par défaut. Si un modèle refuse
> la température demandée, l'appel est automatiquement relancé sans elle.

---

## Commandes CLI

```powershell
python -m src.cli index                 # indexe la base commune
python -m src.cli index --reset         # vide puis réindexe
python -m src.cli index --path "C:\Dossier" --name "Projet"
python -m src.cli ask "ta question"
python -m src.cli status                # état de l'index
python -m src.cli eval                  # évaluation sur tests/eval_questions.yaml
```

---

## 🔬 Le pipeline en détail

1. **Scan** — parcours récursif avec exclusions (patterns, dossiers, taille max).
2. **Parse** — extraction du texte **et** d'une carte de localisation : une entrée
   par page (PDF), paragraphe (DOCX) ou ligne (TXT/MD).
3. **Chunk** — découpage hiérarchique : parents ~2048 caractères, enfants 512
   avec overlap 50. Chaque chunk retient sa position (`char_start`/`char_end`) et
   son repère lisible (`§ 12-15`). Seuls les enfants sont vectorisés ; les parents
   servent de contexte au LLM.
4. **Embed** — vectorisation L2-normalisée, en local sur CPU.
5. **Index** — écriture dans Qdrant (avec le champ `owner`) + index BM25 en mémoire.
6. **Retrieve** — dense (cosinus) + BM25 (lexical), **tous deux filtrés par `owner`**,
   fusion RRF, puis remontée aux chunks parents.
7. **Generate** — prompt avec extraits numérotés, chemins et emplacements ;
   réponse streamée avec citations.

Détail des métadonnées : [`docs/ingestion-metadata.md`](docs/ingestion-metadata.md).

---

## 📁 Structure du code

```
migroo-local/
├── run_api.py              # ▶ Lanceur principal (API + interface web)
├── run_demo.py             # Lanceur Streamlit (débogage)
├── config.yaml             # Sources communes, embedder, LLM, retrieval
├── users.yaml              # Comptes (gitignoré)
├── knowledge_base/         # Documents communs (gitignoré)
├── src/
│   ├── runtime_setup.py    # Proxy, HuggingFace offline, UTF-8, ordre DLL
│   ├── auth.py             # Comptes, hachage, sessions
│   ├── cli.py              # Commandes CLI
│   ├── config.py           # Loader YAML
│   ├── api/server.py       # FastAPI : REST + SSE + admin
│   ├── service/indexer.py  # Indexation par propriétaire, en arrière-plan
│   ├── ingest/
│   │   ├── parsers.py      # PDF/DOCX/MD/TXT + carte de localisation
│   │   ├── chunker.py      # Découpage hiérarchique + repères
│   │   ├── scanner.py      # Parcours du système de fichiers
│   │   └── exclusions.py   # Filtres d'exclusion
│   ├── index/
│   │   ├── embedder.py     # SentenceTransformer
│   │   └── store.py        # Qdrant + filtre owner
│   ├── retrieve/hybrid.py  # Dense + BM25 + RRF
│   ├── generate/llm.py     # Multi-provider, streaming
│   ├── observability/      # Traçage Phoenix (optionnel)
│   └── ui/streamlit_app.py # Ancienne interface
├── frontend/               # Interface web (sans build)
│   ├── index.html
│   ├── styles.css
│   └── app.js
└── docs/                   # Documentation (voir ci-dessous)
```

---

## 📚 Documentation

| Document | Contenu |
|---|---|
| [`plan-action.md`](docs/plan-action.md) | **Feuille de route et état d'avancement** |
| [`frontend-api-contract.md`](docs/frontend-api-contract.md) | Contrat d'API — pour refaire le frontend |
| [`ingestion-metadata.md`](docs/ingestion-metadata.md) | Chaîne d'ingestion et repères de localisation |
| [`deploiement-serveur.md`](docs/deploiement-serveur.md) | Installation sur une machine distante |
| [`ui-design-spec.md`](docs/ui-design-spec.md) | Spécification de l'interface (charte Sonatel) |
| [`dashboard-qdrant.md`](docs/dashboard-qdrant.md) | Explorer la base vectorielle |
| [`observability-phoenix.md`](docs/observability-phoenix.md) | Traçage du pipeline RAG |
| [`benchmark-ingestion.md`](docs/benchmark-ingestion.md) | Comparatif des parseurs et frameworks RAG |

---

## 📊 Dashboard Qdrant

Explorer l'index : collections, chunks, payloads, carte des vecteurs.

→ **http://localhost:6333/dashboard** (le serveur Qdrant doit tourner)

Guide de lecture : [`docs/dashboard-qdrant.md`](docs/dashboard-qdrant.md).

---

## 🛠️ Dépannage

| Symptôme | Cause | Solution |
|---|---|---|
| `Storage folder ... already accessed` | Deux processus sur Qdrant embedded | Passer en mode serveur, ou n'en lancer qu'un |
| `Permission denied (os error 13)` sur reset | Dossier Windows monté dans Docker | Utiliser un **volume Docker nommé** |
| `temperature does not support 0.1` | Modèle de raisonnement OpenAI | Mettre `temperature: null` (repli automatique déjà en place) |
| `WinError 10060` vers huggingface.co | Réseau d'entreprise | Déjà géré : mode HuggingFace hors ligne |
| `504 Gateway Timeout` vers Qdrant | Proxy interceptant localhost | Déjà géré : `NO_PROXY` automatique |
| `OSError WinError 1114` (c10.dll) | Ordre d'import torch/pandas | Déjà géré : torch importé en premier |
| L'interface ne se met pas à jour | Cache navigateur | Déjà géré : `no-cache` + assets versionnés ; sinon `Ctrl+F5` |

Les garde-fous réseau et système sont centralisés dans `src/runtime_setup.py`,
appelé par tous les points d'entrée.

---

## 🗺️ Roadmap

| Étape | Périmètre | État |
|---|---|---|
| **Sprint 0 — Cœur RAG** | CLI, parsing, retrieval hybride, multi-LLM | ✅ |
| **Sprint 0.5 — Interfaces** | Streamlit puis interface web FastAPI + JS | ✅ |
| **Sprint 1 — Multi-utilisateurs** | Comptes, espaces privés, administration | ✅ |
| **Sprint 2 — Passage à l'échelle** | Docling (PPTX/XLSX/OCR), indexation incrémentale, surveillance des dossiers | 🚧 |
| **Sprint 3 — Qualité** | Reranking, relances générées, évaluation RAGAS | 🔜 |
| **Sprint 4 — Entreprise** | SSO/LDAP, historique côté serveur, dépôt de documents depuis l'UI | 🔜 |
| **Sprint 5 — Fédération** | Synchronisation des vecteurs vers Qdrant central, intégration Onyx | 🔜 |

Détail et priorités : [`docs/plan-action.md`](docs/plan-action.md).

---

## 🤝 Contribuer

Architecture modulaire : chaque couche (`ingest`, `index`, `retrieve`, `generate`,
`api`, `ui`) est indépendante.

**Règle d'or** : aucun module métier (`ingest/`, `retrieve/`, `generate/`) ne
dépend de l'interface ni du store. Les nouveautés s'ajoutent en périphérie —
c'est ainsi que l'observabilité, l'authentification et l'API ont été greffées
sans modifier le cœur.
