# 🔌 Contrat d'API Frontend — Migroo

Ce document décrit **tout ce qu'un frontend doit savoir** pour piloter le backend
Migroo. Le frontend actuel (`frontend/`, vanilla JS) n'est qu'**une** implémentation
de ce contrat : tu peux le remplacer par un front généré avec Lovable, React, Vue…
sans toucher au backend.

> Base URL : `http://<hôte>:8000` (le backend sert aussi le front statique sur `/`,
> mais un front externe peut tourner ailleurs — prévoir CORS, voir §6).

---

## 1. `GET /api/health` — état du service

**Réponse** `200 application/json` :
```json
{ "status": "ok", "ready": true }
```
- `ready: false` pendant le chargement initial du pipeline (~20 s au démarrage).
- Usage : afficher un indicateur de disponibilité ; désactiver l'input tant que
  `ready` n'est pas `true`.

## 2. `GET /api/stats` — configuration et métriques de l'index

**Réponse** `200` :
```json
{
  "chunks": 188,
  "documents": 4,
  "sources": [ { "name": "Base de connaissances", "path": "knowledge_base", "type": null } ],
  "embedder": { "model": "sentence-transformers/all-MiniLM-L6-v2", "dim": 384, "device": "cpu" },
  "vector_store": { "type": "qdrant", "collection": "migroo_local", "mode": "serveur" },
  "llm": { "provider": "groq", "model": "llama-3.3-70b-versatile" },
  "retrieval": { "top_k_dense": 20, "top_k_bm25": 20, "top_k_final": 5, "hybrid_alpha": 0.5 }
}
```
- Usage : panneau « Pipeline actif » / sidebar.

## 3. `GET /api/documents` — base de connaissances (transparence)

**Réponse** `200` :
```json
{
  "count": 4,
  "total_chunks": 155,
  "documents": [
    {
      "fichier": "Strategie_Migration_SI_Commercial_v2.docx",
      "type": "docx",
      "source": "Base de connaissances",
      "chunks": 127,
      "repertoire": "C:\\...\\knowledge_base",
      "chemin": "C:\\...\\knowledge_base\\Strategie_Migration_....docx"
    }
  ]
}
```
- Usage : afficher la liste exhaustive des documents indexés (exigence de
  transparence du produit). À recharger après une ré-indexation.

## 3bis. `POST /api/open` — ouvrir un document dans l'explorateur

**Paramètre query** : `path` (chemin complet, tel que fourni par `chemin` dans
`/api/documents` ou l'événement `sources`).

**Réponse** `200` : `{ "ok": true, "path": "C:\\…\\x.docx" }`

**Erreurs** : `400` chemin invalide · `404` fichier introuvable ·
`403` chemin hors des sources autorisées · `500` échec d'ouverture.

> 🔒 **Sécurité** : seuls les chemins situés sous un dossier déclaré dans
> `config.yaml` (`sources`) sont acceptés. Un chemin arbitraire est refusé (403).
> L'ouverture se fait sur la machine **qui héberge le backend**, pas sur celle du
> navigateur — pertinent uniquement en usage local ou poste à poste.

## 4. `GET /api/ask` — poser une question (SSE, streaming)

**Paramètres query :**

| Param | Type | Requis | Description |
|---|---|---|---|
| `q` | string | ✅ | La question de l'utilisateur. |
| `history` | string (JSON) | ❌ | Historique conversationnel : tableau JSON `[{"role":"user"\|"assistant","content":"..."}]`. Envoyer les **6 derniers messages**. Indispensable pour les questions de suivi (« et qui doit les traiter ? »). |

**Réponse** : flux **Server-Sent Events** (`text/event-stream`). Événements émis
**dans cet ordre** :

### 4.1 `event: trace` (1 fois)
La transparence du pipeline. `data` :
```json
{
  "dense":  { "latency_ms": 38, "results": [ { "score": 0.71, "text": "…240 chars…", "source": "Base de connaissances", "path": "C:\\…" } ] },
  "bm25":   { "latency_ms": 2,  "results": [ …même forme… ] },
  "fusion": { "latency_ms": 51, "kept": 4 }
}
```

### 4.2 `event: sources` (1 fois)
Les chunks retenus pour la réponse. `data` :
```json
[
  {
    "fichier": "x.docx",
    "score": 0.032,
    "source": "Base de connaissances",
    "chemin": "C:\\…\\x.docx",
    "emplacement": "§ 12-15"
  }
]
```

| Champ | Description |
|---|---|
| `fichier` | Nom du fichier source |
| `score` | Score de fusion RRF (plus haut = plus pertinent) |
| `source` | Nom logique de la source configurée |
| `chemin` | Chemin complet, utilisable avec `POST /api/open` |
| `emplacement` | **Repère de localisation** dans le document : `p. 3` (PDF), `§ 12-15` (DOCX), `l. 40-52` (TXT/MD). Chaîne vide si indisponible — voir [ingestion-metadata.md](ingestion-metadata.md). |

> ⚠️ `emplacement` n'est renseigné que pour les documents indexés **après**
> l'ajout de cette fonctionnalité. Un index plus ancien renvoie `""` : il faut
> ré-indexer (`python -m src.cli index --reset`).

### 4.3 `event: token` (n fois)
Un fragment de la réponse, à concaténer. `data` :
```json
{ "t": "Le Go2Run comprend " }
```

### 4.4 `event: done` (1 fois, termine le flux)
```json
{ "retrieval_ms": 91, "generation_ms": 1480, "tokens_out": 210 }
```
→ Fermer l'`EventSource` à la réception. En cas d'erreur réseau, `EventSource`
émet `onerror` : fermer et afficher un message.

**Exemple client minimal :**
```js
const hist = encodeURIComponent(JSON.stringify(lastSixMessages));
const es = new EventSource(`/api/ask?q=${encodeURIComponent(q)}&history=${hist}`);
es.addEventListener("token", e => answer += JSON.parse(e.data).t);
es.addEventListener("done", () => es.close());
```

**Responsabilité du front** : conserver l'historique `[{role, content}]` localement
et le renvoyer à chaque question. Le backend est *stateless* (aucune session côté
serveur) — c'est voulu, pour la scalabilité multi-utilisateurs.

---

## 5. Charte graphique (si tu régénères un front)

| Élément | Valeur |
|---|---|
| Orange Sonatel (primaire, accents, badges) | `#FF7900` |
| Noir (bandeau, boutons) | `#000000` |
| Texte | `#141414` |
| Fond | `#FFFFFF`, secondaire `#F4F4F4` |
| Signature visuelle | carré orange + bandeau noir (style groupe Orange) |
| Boutons | noirs, hover orange |

Composants attendus (parité avec le front actuel) :
1. Bandeau de marque + indicateur de santé (poll `/api/health`).
2. Sidebar : métriques (`/api/stats`) + liste documents (`/api/documents`).
3. Chat avec réponse **streamée** token par token.
4. Sous chaque réponse : métriques (latences, tokens), sources dépliables,
   panneau « pipeline complet » (onglets Dense / BM25 / Fusion depuis `trace`).

---

## 6. Front hébergé ailleurs (Lovable, dev local React…)

Le backend ne définit pas de CORS par défaut (front servi par la même origine).
Pour un front externe, ajouter dans `src/api/server.py` :
```python
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"],
                   allow_methods=["GET"], allow_headers=["*"])
```

## 7. Évolutions prévues du contrat (à anticiper côté front)

- `POST /api/index` (déclencher une ré-indexation depuis l'UI) — à venir.
- Authentification (SSO/LDAP Sonatel) : prévoir l'envoi d'un header `Authorization`.
- `GET /api/ask` pourrait devenir `POST` si l'historique dépasse la limite d'URL
  (~2000 caractères en pratique) — le front doit isoler l'appel dans une fonction.
