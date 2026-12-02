# 📊 Guide du Dashboard Qdrant — Migroo Local

Ce document explique **comment lire et utiliser** le tableau de bord Qdrant pour
visualiser la base vectorielle de Migroo, et **définit tous les termes** que tu y
rencontreras (chunk, embedding, similarité sémantique, payload, etc.).

> **À qui s'adresse ce guide ?** À toi, même si tu n'es pas spécialiste du RAG.
> Chaque terme technique est défini avec une analogie simple.

---

## 1. Accéder au dashboard

Le dashboard est servi par le **serveur Qdrant** (lancé via Docker), pas par Migroo.

| URL | Ce que tu obtiens |
|---|---|
| `http://localhost:6333` | JSON de version (`{"title":"qdrant...","version":"..."}`) — **c'est normal**, ce n'est pas le dashboard |
| **`http://localhost:6333/dashboard`** | 🎨 **L'interface graphique** (c'est ici qu'il faut aller) |
| `http://localhost:6333/collections` | Liste JSON brute des collections |

> ⚠️ Si tu vois seulement du JSON, c'est que tu as oublié `/dashboard` à la fin de l'URL.

### Pré-requis : le serveur doit tourner

```powershell
# Démarrer le serveur Qdrant (monte le dossier de données local)
docker run -d --name migroo-qdrant -p 6333:6333 -v ${PWD}/data/qdrant:/qdrant/storage qdrant/qdrant
```

Et dans `config.yaml`, Migroo doit pointer vers le serveur (pas le fichier) :

```yaml
vector_store:
  type: qdrant
  collection: migroo_local
  url: "http://localhost:6333"   # ← mode serveur actif
```

> ⚠️ **Ne jamais** faire tourner Migroo en mode fichier (`path`) **et** le serveur
> Docker en même temps sur le même dossier `./data/qdrant` : Qdrant verrouille le
> dossier, tu aurais un conflit. Choisis l'un ou l'autre. En mode serveur, tout
> passe par `url:`.

---

## 2. Le vocabulaire essentiel (à lire en premier)

Avant de regarder l'interface, voici les concepts. Ils s'enchaînent logiquement.

### 📄 Document
Un fichier d'origine sur ton PC : un `.pdf`, `.docx`, `.md`, `.txt`.
Exemple : `rapport_kaabu_2025.pdf`.

### ✂️ Chunk (« morceau »)
Un document entier est trop gros pour être traité d'un bloc. Migroo le **découpe
en petits morceaux** appelés *chunks* (≈ 512 caractères ici).

> **Analogie** : un livre (document) découpé en paragraphes (chunks). Quand tu
> cherches une info, tu ne cites pas le livre entier, tu pointes le bon paragraphe.

Migroo utilise un **découpage hiérarchique** :
- **child chunk** (`is_parent = false`) : petit morceau précis, utilisé pour la
  **recherche** (plus c'est petit, plus c'est précis).
- **parent chunk** (`is_parent = true`) : morceau plus large qui **contient** le
  child, utilisé pour donner du **contexte au LLM** dans la réponse finale.

> **Pourquoi deux niveaux ?** On cherche avec les petits (précision) mais on
> répond avec les grands (contexte complet). C'est le meilleur des deux mondes.

### 🔢 Embedding (= vecteur)
Un *embedding* est la **traduction d'un chunk de texte en une liste de nombres**
(ici **384 nombres**, on dit « 384 dimensions »). Ce sont ces nombres que la
machine compare entre eux.

> **Analogie** : on transforme chaque chunk en **coordonnées GPS** dans un espace
> à 384 dimensions. Deux textes qui parlent de la même chose se retrouvent
> géographiquement proches dans cet espace.

Le modèle qui fait cette traduction s'appelle l'**embedder**
(ici `sentence-transformers/all-MiniLM-L6-v2`).

### 📍 Point
Dans Qdrant, un **point** = un embedding + son **payload** (voir ci-dessous) + un id.
Dans Migroo, **1 point = 1 chunk** (child ou parent). Tu as 279 points = 279 chunks.

### 🏷️ Payload (« métadonnées »)
Les **informations attachées** à chaque point, en plus du vecteur. Migroo stocke :

| Champ du payload | Signification |
|---|---|
| `text` | Le texte brut du chunk |
| `source_path` | Chemin complet du fichier sur le PC (`C:\...\rapport.pdf`) |
| `source_name` | Nom logique de la source (« Documents », « Bureau »…) |
| `parent_id` | Identifiant du parent auquel ce child est rattaché |
| `is_parent` | `true` = chunk parent (contexte), `false` = child (recherche) |

> Le payload permet de **filtrer** (« montre-moi seulement les children ») et de
> **citer la source** dans la réponse (chemin du fichier).

### 🧲 Similarité sémantique
La **proximité de sens** entre deux textes, mesurée par la distance entre leurs
embeddings.

> **Sémantique = le sens, pas les mots exacts.** « voiture » et « automobile »
> n'ont aucun mot en commun mais sont sémantiquement très proches. Leurs vecteurs
> seront donc très proches dans l'espace.

C'est ce qui différencie la recherche vectorielle d'un simple « Ctrl+F ».

### 📐 Distance / Score (Cosine)
Pour mesurer la similarité, Migroo utilise la **distance cosinus** (`Cosine`).
Le **score** retourné va de **0 à 1** :
- **proche de 1** → très similaire (très pertinent) ✅
- **proche de 0** → sans rapport ❌

> **Analogie** : on regarde si deux flèches (vecteurs) pointent dans la même
> direction. Même direction = même sens = score élevé.

### 🔀 Recherche hybride (le moteur de Migroo)
Migroo ne se contente pas de la recherche vectorielle. Il combine **deux moteurs** :

1. **Recherche dense (vectorielle)** : trouve par le **sens** (embeddings).
2. **BM25 (lexicale)** : trouve par les **mots exacts** (comme un moteur classique).
   Indispensable pour les noms propres, références, codes produits.

Puis il **fusionne** les deux listes avec **RRF** (*Reciprocal Rank Fusion*) :
un algorithme qui récompense les chunks bien classés par **les deux** moteurs.

> **Pourquoi les deux ?** Le dense rate parfois un nom propre exact ; le BM25 rate
> les synonymes. Ensemble, ils se complètent. Le dashboard Qdrant montre surtout
> la partie **dense** ; la fusion complète sera visible dans Phoenix (Phase 2).

---

## 3. Visite guidée de l'interface

Le menu de gauche du dashboard contient principalement : **Collections**,
**Visualize**, **Console**, **Tutorial**.

### 3.1 — Collections

Une **collection** = un ensemble de points partageant la même configuration
(même taille de vecteur, même distance). Migroo en a une seule : **`migroo_local`**.

En cliquant dessus, tu vois les **indicateurs clés** :

| Indicateur | Signification | Valeur attendue chez toi |
|---|---|---|
| **Points count** | Nombre de chunks stockés | `279` |
| **Vectors size / dim** | Dimensions de chaque embedding | `384` |
| **Distance** | Métrique de similarité | `Cosine` |
| **Status** | Santé de la collection | `green` ✅ (yellow = optimisation en cours, red = problème) |
| **Segments** | Sous-fichiers internes de stockage | variable (détail technique, ignore-le) |

#### Parcourir les points
Tu peux faire défiler la liste des points. Chaque point affiche son **id**, un
aperçu du **payload** (dont le `text`) et permet de voir le vecteur brut.

#### Filtrer les points
Pour ne voir que les **children** (les morceaux de recherche), applique un filtre :
```json
{
  "must": [
    { "key": "is_parent", "match": { "value": false } }
  ]
}
```
Inverse (`value: true`) pour ne voir que les **parents**.

---

### 3.2 — Visualize (la carte des embeddings) ⭐

C'est l'onglet le plus parlant visuellement. Qdrant **projette** tes embeddings
de 384 dimensions vers un **plan 2D** pour que tu puisses les *voir*.

> ⚠️ **Important** : passer de 384D à 2D est une **simplification**. Deux points
> proches sur la carte sont *probablement* proches en réalité, mais la carte
> déforme forcément un peu (impossible de tout préserver en aplatissant). À lire
> comme une **tendance**, pas une vérité absolue.

#### Requête de base
```json
{
  "limit": 279
}
```
→ Affiche tous tes chunks sous forme de nuage de points.

#### Colorer par source (recommandé)
```json
{
  "limit": 279,
  "color_by": { "payload": "source_name" }
}
```
→ Chaque source (Documents, Bureau…) a une couleur. Tu vois immédiatement si tes
documents se regroupent par thème.

#### Ne visualiser que les children
```json
{
  "limit": 279,
  "filter": {
    "must": [ { "key": "is_parent", "match": { "value": false } } ]
  },
  "color_by": { "payload": "source_name" }
}
```

#### Comment lire la carte
- **Un point** = un chunk.
- **Des points serrés en grappe (cluster)** = des chunks au sens proche
  (même sujet, même vocabulaire).
- **Un point isolé** = un chunk au contenu unique / hors-sujet par rapport au reste.
- **Deux clusters éloignés** = deux thématiques distinctes dans ton corpus.

> **Ce que ça t'apprend** : si tu poses une question sur un sujet et que les
> chunks pertinents forment un beau cluster, le retrieval sera probablement bon.
> Si tout est mélangé en bouillie, c'est un signe que le découpage ou l'embedder
> mérite d'être ajusté.

---

### 3.3 — Console (requêtes API manuelles)

Une zone où taper des requêtes API Qdrant à la main et voir le JSON de réponse.
Utile pour des vérifications rapides.

**Compter les points :**
```http
POST collections/migroo_local/points/count
{
  "exact": true
}
```

**Voir 3 points avec leur payload :**
```http
POST collections/migroo_local/points/scroll
{
  "limit": 3,
  "with_payload": true,
  "with_vector": false
}
```

**Recherche par similarité** (il faut fournir un vecteur de 384 nombres ; en
pratique c'est Migroo qui le génère via l'embedder — la console sert surtout à
inspecter, pas à chercher en langage naturel).

---

### 3.4 — Tutorial / Info

Liens et exemples fournis par Qdrant. Optionnel, c'est de la documentation produit.

---

## 4. Cheat-sheet (mémo express)

| Tu veux… | Va dans… | Fais… |
|---|---|---|
| Voir combien de chunks sont indexés | Collections → `migroo_local` | Lis **Points count** |
| Lire le contenu d'un chunk | Collections → parcourir les points | Regarde le champ `text` du payload |
| Voir d'où vient un chunk | Payload du point | Champs `source_path` / `source_name` |
| Distinguer recherche / contexte | Filtre payload | `is_parent: false` (children) vs `true` (parents) |
| Voir la carte de mes documents | **Visualize** | `{"limit":279,"color_by":{"payload":"source_name"}}` |
| Vérifier la santé de la base | Collections | **Status = green** |
| Exécuter une requête brute | **Console** | `POST collections/migroo_local/points/scroll` |

---

## 5. Ce que le dashboard NE montre PAS (→ Phase 2 : Phoenix)

Le dashboard Qdrant est excellent pour **explorer la base** et **voir la carte des
embeddings**, mais il ne montre pas :

- ❌ Le **pipeline complet d'une requête** : dense → BM25 → fusion RRF → prompt → réponse.
- ❌ La **contribution de BM25** (le dashboard ne connaît que le dense vectoriel).
- ❌ Les **métriques de qualité** du retrieval (les bons chunks sont-ils remontés ?).
- ❌ Le **traçage temps réel** question par question.

Ces fonctions seront ajoutées en **Phase 2** via un module **optionnel et additif**
`src/observability/` branché sur **Phoenix (Arize)** — sans modifier le cœur
(`ingest/`, `retrieve/`, `generate/`), conformément à l'architecture modulaire.

> Rappel : l'onglet **« 🔬 Pipeline complet »** déjà présent dans l'interface
> Streamlit de Migroo couvre une partie de ce traçage (dense / BM25 / RRF / prompt).

---

## 6. Glossaire ultra-rapide

| Terme | En une phrase |
|---|---|
| **Document** | Le fichier d'origine (PDF, DOCX…). |
| **Chunk** | Un petit morceau de document. |
| **Child / Parent** | Petit morceau précis (recherche) / grand morceau (contexte). |
| **Embedding / Vecteur** | La traduction d'un texte en 384 nombres. |
| **Dimension** | Une des 384 coordonnées d'un embedding. |
| **Point** | Dans Qdrant : 1 embedding + payload + id (= 1 chunk). |
| **Payload** | Les métadonnées attachées (texte, chemin, source…). |
| **Collection** | Un ensemble de points de même config. |
| **Similarité sémantique** | Proximité de *sens* entre deux textes. |
| **Cosine / Distance** | La façon de mesurer cette proximité (score 0→1). |
| **Recherche dense** | Recherche par le sens (embeddings). |
| **BM25** | Recherche par mots exacts (lexicale). |
| **RRF** | Algorithme qui fusionne dense + BM25. |
| **Cluster** | Une grappe de points proches = un thème. |
| **Embedder** | Le modèle qui crée les embeddings. |
