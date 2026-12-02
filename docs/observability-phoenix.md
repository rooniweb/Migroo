# 🔭 Guide Phoenix — Traçage & Observabilité du pipeline RAG

Ce document explique **Phoenix** (Arize), l'outil qui te permet de *voir* ce qui se
passe à l'intérieur de Migroo pour **chaque requête** : quels documents ont été
récupérés, avec quels scores, quel prompt a été envoyé au LLM, et quelle réponse
il a produite.

> **Complémentaire au dashboard Qdrant.**
> - **Qdrant Dashboard** (`docs/dashboard-qdrant.md`) = explorer la **base** (les
>   vecteurs stockés, la carte des embeddings).
> - **Phoenix** = tracer le **comportement** (le pipeline d'une question, en direct).

---

## 1. Le principe en une image

```
        Question de l'utilisateur
                  │
   ┌──────────────▼───────────────┐
   │   span CHAIN  "migroo.query"  │  ← englobe toute la requête
   │  ┌─────────────────────────┐  │
   │  │  span RETRIEVER         │  │  ← BM25 + dense + RRF
   │  │  • documents récupérés  │  │     (contenu, score, source de chaque chunk)
   │  └─────────────────────────┘  │
   │  ┌─────────────────────────┐  │
   │  │  span LLM               │  │  ← appel au modèle
   │  │  • system + user prompt │  │     (messages d'entrée)
   │  │  • réponse générée      │  │     (sortie + tokens)
   │  └─────────────────────────┘  │
   └───────────────────────────────┘
                  │
            Réponse sourcée
```

Chaque **span** est une étape mesurée (durée, entrées, sorties). Phoenix les
regroupe en **traces** (une trace = une requête) et les affiche dans une UI web.

---

## 2. Vocabulaire

| Terme | Définition simple |
|---|---|
| **Trace** | L'enregistrement complet d'**une requête**, du début à la fin. |
| **Span** | Une **étape** dans la trace (retrieval, appel LLM…). A une durée, des attributs d'entrée/sortie. |
| **Span kind** | Le **type** d'étape. Migroo en émet 3 : `CHAIN`, `RETRIEVER`, `LLM`. |
| **OpenInference** | La **convention** (standard) qui nomme les attributs des spans pour le RAG/LLM. Phoenix la comprend nativement. |
| **OpenTelemetry (OTel)** | La **tuyauterie** technique qui transporte les spans depuis Migroo jusqu'à Phoenix. |
| **Projet** | Un espace nommé dans Phoenix qui regroupe tes traces. Ici : `migroo-local`. |
| **Latence** | Le temps qu'a pris un span (en ms). |

### Les 3 span kinds de Migroo

| Kind | Émis par | Ce qu'il capture |
|---|---|---|
| **CHAIN** | `traced_query_span()` | La requête entière (span racine, parent des deux autres). Entrée = la question. |
| **RETRIEVER** | `traced_retrieve()` | Les chunks récupérés : contenu, score de fusion, chemin source, métadonnées. |
| **LLM** | `traced_generate_stream()` | Le modèle utilisé, les messages (system + user), la réponse, l'estimation des tokens in/out. |

---

## 3. Démarrage

### 3.1 — Lancer le serveur Phoenix (une fois)

Phoenix tourne comme un **serveur séparé**, exactement comme Qdrant. Via Docker :

```powershell
docker run -d --name migroo-phoenix -p 6006:6006 arizephoenix/phoenix:latest
```

> **Pourquoi un serveur séparé et pas embarqué ?** Le mode embarqué
> (`px.launch_app()`) s'est révélé instable sur Windows (« server took too long to
> start ») et perturbait Streamlit. Un serveur dédié est fiable et découplé du
> cycle de vie de l'app.

L'UI est ensuite sur **http://localhost:6006**.

> 🔒 **Confidentialité** : Phoenix tourne 100% en local. Aucune trace, aucun
> document ne quitte le PC. Conforme à l'invariant de Migroo.

### 3.2 — Installer les dépendances (une fois)

```powershell
.myenv\Scripts\activate
pip install -r requirements-observability.txt
```

> Ces paquets sont **optionnels** : le cœur de Migroo fonctionne sans eux. S'ils
> sont absents, le traçage se désactive silencieusement (no-op) et l'app marche
> normalement.

### 3.3 — Activer le traçage dans l'app

```powershell
python run_demo.py
```

Dans la **sidebar** Streamlit :
1. Coche **« Activer le traçage RAG »**.
2. Clique sur **« 🔗 Ouvrir l'UI Phoenix »**.
3. Pose une question → la trace apparaît dans Phoenix en quelques secondes.

---

## 4. Lire l'interface Phoenix

### 4.1 — Liste des traces
Sur `http://localhost:6006`, sélectionne le projet **`migroo-local`**. Tu vois la
liste des requêtes posées, avec pour chacune :
- la **question** (input),
- la **latence totale**,
- le **nombre de spans**,
- le statut (OK / erreur).

### 4.2 — Détail d'une trace
Clique sur une trace → l'arbre des spans s'affiche (`CHAIN` → `RETRIEVER` + `LLM`).

**Dans le span RETRIEVER**, déplie les attributs `retrieval.documents` :
- `document.content` → le texte du chunk (parent) envoyé au LLM
- `document.score` → le score de fusion RRF
- `document.id` → le chemin du fichier source
- `document.metadata` → source_name / source_path (JSON)

**Dans le span LLM**, tu vois :
- `llm.model_name` → ex. `llama-3.3-70b-versatile`
- `llm.input_messages` → le system prompt + le user prompt (contexte injecté)
- `output.value` → la réponse générée
- `llm.token_count.prompt` / `.completion` → estimation des tokens

### 4.3 — Ce que ça t'apprend concrètement
- **Le bon chunk est-il remonté ?** Regarde les documents du RETRIEVER : si le
  passage pertinent n'y est pas, le problème est dans le retrieval (chunking,
  embedder, top_k), pas dans le LLM.
- **Le LLM a-t-il bien utilisé le contexte ?** Compare `output.value` aux
  documents : hallucination = réponse non soutenue par les chunks.
- **Où est la lenteur ?** Compare les latences RETRIEVER vs LLM.

---

## 5. Architecture du traçage (pour développeurs)

```
 Points d'entrée (UI Streamlit / CLI)
        │  importent
        ▼
 src/observability/           ← module ADDITIF
   ├─ phoenix_setup.init_phoenix()   → enregistre l'exporteur OTel (HTTP :6006)
   └─ tracing.traced_*()             → enveloppent les appels du cœur en spans
        │  appellent (lecture seule)
        ▼
 Cœur : retrieve/hybrid.py, generate/llm.py   ← JAMAIS modifié
```

**Règle d'or** : la dépendance va *entrée → observability → (lit) cœur*. Le cœur
n'importe jamais `observability`. On peut supprimer tout le dossier
`src/observability/` sans casser Migroo.

**Pourquoi des wrappers et pas de l'auto-instrumentation ?** Migroo n'utilise pas
un framework connu (LangChain/LlamaIndex) que Phoenix instrumenterait
automatiquement : notre pipeline est *custom*. On crée donc les spans à la main,
au format OpenInference, autour des méthodes publiques existantes.

### Détails d'implémentation
- **Export HTTP** (`protocol="http/protobuf"`, endpoint `/v1/traces`) et non gRPC :
  le serveur Phoenix embarqué/Docker n'expose pas le port gRPC `:4317` par défaut.
- **`batch=False`** : les spans sont envoyés immédiatement (pratique en démo ;
  passer à `batch=True` en production pour les performances).
- **Passthrough** : si `get_tracer()` est `None`, chaque wrapper appelle
  directement la fonction d'origine. Zéro surcoût, zéro changement de comportement.

---

## 6. Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| Sidebar : « Serveur Phoenix injoignable » | Conteneur Docker non démarré | `docker start migroo-phoenix` (ou `docker run ...`) |
| Sidebar : « Phoenix non installé » | Deps optionnelles absentes | `pip install -r requirements-observability.txt` |
| `StatusCode.UNAVAILABLE` sur `:4317` | Export en gRPC au lieu de HTTP | Déjà corrigé (HTTP forcé dans `phoenix_setup.py`) |
| Aucune trace ne s'affiche | Mauvais projet sélectionné | Choisir le projet `migroo-local` dans l'UI |
| `ModuleNotFoundError: msvcrt` à la fermeture | Artefact d'arrêt de l'interpréteur Windows | Cosmétique, sans impact — ignorer |

---

## 7. Pour aller plus loin (idées Phase 2+)

- **Carte UMAP des embeddings dans Phoenix** : pousser les vecteurs du corpus pour
  une projection 2D enrichie (clusters, requêtes vs documents).
- **Évaluation qualité (RAGAS)** : mesurer faithfulness / context precision sur un
  jeu de questions, visualisé dans Phoenix.
- **Batch + sampling** en production pour limiter le volume de traces.
