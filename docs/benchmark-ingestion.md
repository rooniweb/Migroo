# 📊 Benchmark — Parsing & ingestion pour le chantier « centaines de documents »

Objectif : choisir la brique de **parsing/ingestion** pour passer de 4 documents
(.docx/.txt) à des **centaines de documents de tout type** (PDF scannés, PPTX,
XLSX, e-mails, images…), en restant **on-premise** (confidentialité Sonatel).

> Distinction importante : un **parseur** (Docling, Unstructured…) transforme un
> fichier en texte/structure. Un **framework RAG** (LlamaIndex, Haystack…)
> orchestre tout le pipeline. Les deux se combinent. §1 = parseurs, §2 = frameworks.

---

## 1. Benchmark des parseurs de documents

| Critère | **Docling** (IBM) | **Unstructured** | **LlamaParse** (LlamaIndex) | **MarkItDown** (Microsoft) | **PyMuPDF4LLM** | Stack actuelle (pypdf + python-docx) |
|---|---|---|---|---|---|---|
| **Formats** | PDF, DOCX, PPTX, XLSX, HTML, images, audio (ASR) | ~25 formats (+ e-mails .eml/.msg) | PDF, DOCX, PPTX… | Office, PDF, images, audio, ZIP | PDF uniquement | PDF, DOCX, MD, TXT |
| **Tableaux** | ⭐⭐⭐ excellent (TableFormer, structure préservée) | ⭐⭐ correct | ⭐⭐⭐ très bon | ⭐ basique | ⭐⭐ bon | ❌ perdus |
| **PDF scannés (OCR)** | ✅ intégré (EasyOCR/Tesseract) | ✅ intégré | ✅ | ❌ (via plugin) | ❌ | ❌ |
| **Mise en page complexe** (colonnes, en-têtes) | ⭐⭐⭐ modèles de layout dédiés | ⭐⭐ | ⭐⭐⭐ | ⭐ | ⭐⭐ | ⭐ |
| **Sortie** | Markdown/JSON structuré + hiérarchie | éléments typés (Title, Table…) | Markdown | Markdown | Markdown | texte brut |
| **100 % local** | ✅ | ✅ (version open source) | ❌ **API cloud** | ✅ | ✅ | ✅ |
| **Vitesse CPU** | moyenne (modèles ML) ; OK en batch nocturne | moyenne | rapide (mais cloud) | très rapide | très rapide | très rapide |
| **Licence** | MIT | Apache 2.0 (open core) | SaaS payant après quota | MIT | AGPL ⚠️ | — |
| **Intégrations** | LlamaIndex, LangChain, Haystack | idem | LlamaIndex | léger, autonome | LlamaIndex | — |

### ✅ Recommandation parseur : **Docling**

1. **Confidentialité** : 100 % local — LlamaParse est éliminé d'office (cloud).
2. **Qualité tableaux** : tes documents (plannings de migration, devis,
   CR) sont pleins de tableaux ; Docling est le meilleur open source sur ce point.
3. **OCR intégré** : les PDF scannés arriveront forcément.
4. **Sortie structurée** : titres/sections hiérarchisés → améliore directement le
   chunking hiérarchique parent/enfant déjà en place.
5. **Licence MIT**, soutenu par IBM, intégrable sans framework.

**Plan d'intégration sans casser l'architecture** : remplacer l'intérieur de
`src/ingest/parsers.py` par des appels Docling (même interface d'entrée/sortie),
le reste du pipeline (chunker, embedder, store) ne change pas. Prévoir un
fallback MarkItDown pour les formats exotiques légers.

---

## 2. Frameworks RAG complets — « est-ce que je réinvente la roue ? »

Réponse honnête : **en partie oui, et c'était le bon choix au départ.** Ton
pipeline (hybride BM25+dense+RRF, chunking parent/enfant, citations) reproduit
les bonnes pratiques de l'état de l'art — tu sais donc exactement ce que tu fais,
et il n'y a **aucune boîte noire**. Mais à l'échelle (centaines de docs, équipes,
multi-formats), ces projets offrent ce que tu devrais sinon recoder :

| Projet | Type | Points forts | Ce que ça t'apporterait | Risque |
|---|---|---|---|---|
| **LlamaIndex** | bibliothèque Python | ingestion pipelines, 300+ readers, retrievers avancés (auto-merging, query rewriting), intégration Docling/Qdrant/Phoenix | garder TON archi mais remplacer des briques par les siennes (ex. ingestion + transformations incrémentales) | dépendance lourde, API qui bouge vite |
| **Haystack** (deepset) | bibliothèque Python | pipelines déclaratifs robustes, prod-grade, très bon hybride | équivalent LlamaIndex, plus stable, plus verbeux | moins de connecteurs |
| **RAGFlow** | plateforme clé en main (Docker) | parsing « deep document » intégré, UI d'admin des bases, citations visuelles | remplace TOUT ton backend + admin | boîte noire, personnalisation limitée, lourd |
| **Kotaemon** | app RAG clé en main | UI propre, citations, multi-utilisateurs léger | démo rapide | projet plus jeune |
| **Onyx** (ex-Danswer) | plateforme entreprise | connecteurs SaaS, SSO, permissions | déjà dans ta roadmap serveur (mémoire collective) | pas pour le RAG personnel local |
| **LightRAG / GraphRAG** | bibliothèques | graphe de connaissances + RAG | questions « globales » multi-documents | complexité, coût d'indexation |

### ✅ Recommandation framework

**N'abandonne pas ton cœur — hybride-le.** Stratégie en 2 temps :
1. **Court terme (chantier centaines de docs)** : intègre **Docling** dans ton
   `ingest/` + indexation **incrémentale** (hash de fichier → ne ré-embedder que
   le nouveau/modifié). C'est le vrai goulot, pas le retrieval.
2. **Moyen terme** : adopte **LlamaIndex comme bibliothèque** (pas comme cadre
   imposé) là où il fait mieux : `IngestionPipeline` (cache, upserts), readers
   exotiques (.msg, .eml), éventuellement query rewriting. Ton API/front/Qdrant
   restent inchangés.

Ce que tu as déjà et que beaucoup de frameworks ne donnent pas tel quel :
- la **transparence pipeline** exposée à l'utilisateur (ta marque de fabrique),
- le mode **100 % local + serveur partagé** avec le même code,
- la traçabilité Phoenix branchée sur TES spans.

---

## 3. Observabilité « live » de l'indexation (chunks, embeddings, upserts)

| Besoin | Outil | État |
|---|---|---|
| Suivre les **requêtes** (retrieval, LLM, latences) | **Phoenix** | ✅ déjà en place (`src/observability/`) |
| Explorer **chunks/vecteurs** stockés | **Qdrant Dashboard** | ✅ déjà en place (mode serveur) |
| Suivre l'**indexation en live** (fichier en cours, chunks produits, vitesse d'embedding, upserts) | à instrumenter | 🔜 plan ci-dessous |

**Plan (additif)** : émettre des spans Phoenix aussi pendant `cli index` —
un span racine `index.run`, un span par fichier (`parse.file` avec nb de chunks),
un span par batch d'embedding (`embed.batch` avec durée/temps par chunk), un span
par upsert Qdrant. Résultat : timeline live dans Phoenix pendant l'indexation,
avec les fichiers lents/échoués immédiatement visibles. (~80 lignes dans
`src/observability/`, zéro modification du cœur — même patron que les wrappers
existants.)

---

## 4. Synthèse des décisions proposées

| Sujet | Décision |
|---|---|
| Parsing centaines de docs | **Docling** dans `ingest/parsers.py` (+ fallback MarkItDown) |
| Indexation à l'échelle | **incrémentale** par hash de fichier (à implémenter) |
| Framework | rester sur ton cœur, adopter **LlamaIndex en bibliothèque** pour l'ingestion |
| Observabilité indexation | spans Phoenix sur parse/embed/upsert (module additif) |
| Observabilité requêtes | Phoenix (en place) |
| Exploration vecteurs | Qdrant Dashboard (en place) |
