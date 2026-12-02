# 🗺️ Plan d'action Migroo — vers une application RAG complète

> Document de pilotage. Mis à jour à chaque avancée. Statuts : ✅ fait · 🔨 en cours · ⬜ à faire

## Sprint 1 — Utilisateurs & multi-tenant (2026-08) — ✅ TERMINÉ

| # | Objectif | Statut |
|---|---|---|
| S1 | Support du modèle OpenAI `gpt-5.6-luna` (+ repli auto sur `temperature`) | ✅ |
| S2 | Fichier `users.yaml` (prénoms, noms, logins, mdp hashés PBKDF2) | ✅ |
| S3 | Authentification (login/logout, sessions) + page de configuration utilisateur | ✅ |
| S4 | Répertoires personnels par utilisateur : indexation privée (`owner`) + base globale partagée | ✅ |
| S5 | Interface d'administration de la pipeline RAG (stats, réindexation, utilisateurs) | ✅ |

### Reste à faire sur ce sprint (petits points)
- Compléter `prenom`/`nom` des 6 comptes ajoutés (champs vides dans `users.yaml`)
- Gestion des comptes depuis l'UI admin (aujourd'hui : édition du fichier + redémarrage)

## Sprint 2 — À VENIR : chantier « centaines de documents » (P1)

Prochaine étape décidée : **P1.1 Docling** puis **P1.2 indexation incrémentale**.
Voir le détail en P1 ci-dessous.

### Architecture retenue pour le multi-utilisateur

- **Une seule collection Qdrant**, chaque chunk porte un champ `owner` :
  `"global"` (base commune) ou le login du propriétaire.
- Le retrieval filtre : un utilisateur voit `global` + **ses** documents. Personne
  d'autre ne voit ses documents personnels → confidentialité par construction.
- `users.yaml` (gitignoré) : source de vérité des comptes. Les mots de passe en
  clair sont **hashés automatiquement au premier démarrage** (PBKDF2) et le
  fichier est réécrit sans le clair.
- Rôles : `admin` (interface d'admin, réindexation globale) / `user`.

---

## P1 — Chantier « centaines de documents »

| # | Objectif | Statut | Pourquoi c'est la priorité |
|---|---|---|---|
| P1.1 | Intégrer **Docling** dans `ingest/parsers.py` (PPTX/XLSX/e-mails, OCR, tableaux, titres de section) | ⬜ | Aujourd'hui 4 formats seulement ; les PPTX/XLSX de la base sont ignorés, les PDF scannés illisibles, les tableaux perdus |
| P1.2 | **Indexation incrémentale** par hash de fichier (ne ré-embedder que le nouveau/modifié) | ⬜ | Aujourd'hui c'est tout-ou-rien : à 500 documents, chaque ajout coûte une réindexation complète |
| P1.3 | **Watcher** : détection automatique des ajouts/modifs dans les répertoires indexés | ⬜ | Dépend de P1.2 (sans incrémental, un watcher est inutilisable) |

**Gain attendu de P1.1 sur l'existant** : Docling expose la structure du document
(titres, sections). Les repères de localisation passeraient de `§ 278` (peu
parlant) à `« 5.1 Règles de transformation »` — une amélioration directe de la
fonctionnalité livrée au sprint précédent.

## P2 — Qualité des réponses

| # | Objectif | Statut |
|---|---|---|
| P2.1 | Reranking cross-encoder local après la fusion RRF | ⬜ |
| P2.2 | Relances suggérées générées par le LLM (aujourd'hui codées en dur) | ⬜ |
| P2.3 | Jeu d'évaluation + métriques RAGAS (faithfulness, context precision) | ⬜ |

## P3 — Produit / entreprise

| # | Objectif | Statut |
|---|---|---|
| P3.1 | Authentification locale (users.yaml) → **fait par S2/S3** ; SSO/LDAP Sonatel ensuite | ⬜ |
| P3.2 | Historique des conversations **côté serveur** (aujourd'hui localStorage) | ⬜ |
| P3.3 | Upload de documents depuis l'UI + indexation à la demande | ⬜ |
| P3.4 | Vues « Documents » et « Pipeline » complètes dans l'interface | ⬜ |
| P3.5 | Feedback 👍/👎 persisté (base d'amélioration du ranking) | ⬜ |

## P4 — Identité & vision

| # | Objectif | Statut |
|---|---|---|
| P4.1 | Renommage du produit (proposition : *Xamle*) — décision en attente | ⬜ |
| P4.2 | Mémoire collective : sync vecteurs vers Qdrant central + intégration Onyx (Option D validée) | ⬜ |

---

## Déjà livré (rappel)

- Cœur RAG hybride (BM25 + dense + RRF), chunking parent/enfant, multi-provider LLM
- Repères de localisation (`p. 3`, `§ 12-15`, `l. 40-52`) de l'ingestion à l'UI
- Qdrant serveur Docker (multi-utilisateurs) / embedded (solo)
- Frontend web style Perplexity (charte Sonatel) : streaming SSE, citations, fil
  de discussion continu, historique, panneaux repliables, ouverture explorateur
- Observabilité Phoenix (opt-in), robustesse poste Sonatel (proxy, HF offline, DLL)
- Migration LLM : `openai/gpt-oss-120b` (Groq, gratuit) suite dépréciation llama-3.3
- 9 documents de référence dans `docs/`
