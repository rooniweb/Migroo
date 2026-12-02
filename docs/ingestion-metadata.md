# 📍 Chaîne d'ingestion et métadonnées de localisation

Ce document explique comment un fichier devient des chunks indexés, et surtout
comment Migroo garde la trace de **l'endroit précis** d'où vient chaque extrait
(« p. 3 », « § 12-15 », « l. 40-52 »).

---

## 1. Vue d'ensemble

```
 fichier .pdf/.docx/.txt/.md
        │
        ▼  src/ingest/parsers.py
 ParsedDoc { text, locators[], metadata }
        │      locators = carte des segments du document
        ▼  src/ingest/chunker.py
 Chunk[] { text, metadata{ locator, char_start, char_end } }
        │
        ▼  src/index/store.py     (payload Qdrant = **chunk.metadata)
 Qdrant
        │
        ▼  src/retrieve/hybrid.py → champ "locator"
        ▼  src/api/server.py      → champ "emplacement"
        ▼  frontend               → badge « § 12-15 »
```

Le repère traverse donc toute la chaîne sans jamais être recalculé : il est
figé au moment de l'indexation.

---

## 2. Le vocabulaire

| Terme | Définition |
|---|---|
| **Segment** | Unité naturelle du document : une page (PDF), un paragraphe (DOCX), une ligne (TXT/MD). |
| **LocatorSpan** | Un segment repéré : `(char_start, char_end, kind, number)`. Ex. `(0, 1200, "page", 1)`. |
| **Carte de localisation** (`locators`) | La liste de tous les LocatorSpan d'un document. Produite par le parser. |
| **Repère** (`locator`) | La chaîne lisible calculée pour un chunk. Ex. `« § 12-15 »`. |
| **Offsets** (`char_start` / `char_end`) | Bornes brutes du chunk en caractères dans le texte complet du document. |

---

## 3. Ce que produit chaque parser

Chaque parser de `src/ingest/parsers.py` retourne `(texte, locators)`.

| Extension | Découpage | `kind` | Préfixe affiché |
|---|---|---|---|
| `.pdf` | une entrée par page (`pypdf`) | `page` | `p.` |
| `.docx` | un paragraphe non vide + une ligne par ligne de tableau (`python-docx`) | `para` | `§` |
| `.txt` | une ligne | `line` | `l.` |
| `.md` | une ligne | `line` | `l.` |

Les segments sont recollés avec `\n\n` (sauf TXT/MD, conservés tels quels), et
les bornes en caractères sont calculées au passage par `_assemble()`.

---

## 4. Comment le repère est calculé

Dans `chunk_document()` (`src/ingest/chunker.py`) :

1. `_split_text()` renvoie désormais `(texte, début, fin)` au lieu du seul texte.
2. Les **parents** sont découpés dans le texte complet → offsets absolus directs.
3. Les **children** sont découpés dans le parent → on ajoute l'offset du parent
   pour revenir à des positions absolues dans le document.
4. `format_locator(locators, start, end)` sélectionne tous les segments qui
   **chevauchent** l'intervalle du chunk et produit la chaîne finale :
   - un seul segment → `« p. 3 »`
   - plusieurs → `« § 12-15 »` (du plus petit au plus grand numéro)
   - aucun → `""` (chaîne vide, jamais `null`)

---

## 5. Métadonnées stockées dans Qdrant

En plus des champs existants (`text`, `parent_id`, `source_path`,
`source_name`, `is_parent`), chaque point porte :

| Champ | Type | Exemple | Rôle |
|---|---|---|---|
| `locator` | string | `"§ 12-15"` | Repère lisible, affiché à l'utilisateur |
| `char_start` | int | `20404` | Début du chunk dans le texte du document |
| `char_end` | int | `20916` | Fin du chunk |
| `locator_kind` | string | `"para"` | Type de découpage du document |
| `locator_count` | int | `733` | Nombre de segments du document |

> `char_start` / `char_end` ne sont pas affichés aujourd'hui. Ils sont conservés
> pour une évolution future : surligner le passage exact à l'ouverture du
> document, ou extraire un extrait élargi autour du chunk.

---

## 6. Où l'utilisateur le voit

| Emplacement | Forme |
|---|---|
| Cartes du tiroir droit | Badge `§ 20-25` devant la source et le score |
| Pastilles sous chaque échange | `1 strategie-migration § 1-9` |
| Infobulle de ces pastilles | `…\Strategie_Migration_….docx — § 1-9` |
| Prompt du LLM | Champ `Emplacement :` dans chaque extrait, règle n°7 du prompt système lui demandant de le citer |

---

## 7. Limites connues

- **PDF** : `pypdf` ne donne que le numéro de page, pas la ligne dans la page.
  C'est le niveau de précision attendu d'un lecteur PDF, donc suffisant en
  pratique — mais un PDF d'une seule grande page donnera toujours `p. 1`.
- **DOCX** : la numérotation `§` compte les paragraphes non vides **et** les
  lignes de tableaux. Elle ne correspond donc **pas** à une numérotation visible
  dans Word : c'est un repère *relatif* (situer début / milieu / fin), pas une
  instruction « aller à la ligne N ».
- **Documents sans structure** (un TXT d'une seule ligne très longue) → repère
  peu informatif (`l. 1`).
- **Index antérieur à cette fonctionnalité** → `locator` absent, l'API renvoie
  `""`. Il faut ré-indexer.

---

## 8. Ré-indexation nécessaire

Les métadonnées sont écrites **au moment de l'indexation**. Après toute
modification des parsers ou du chunker :

```bash
python -m src.cli index --reset
```

Vérification rapide que les repères sont bien en base :

```bash
curl -s -X POST http://localhost:6333/collections/migroo_local/points/scroll \
  -H "Content-Type: application/json" \
  -d '{"limit":3,"with_payload":true,"with_vector":false}'
```

Les payloads doivent contenir `locator`, `char_start` et `char_end`.

---

## 9. Évolutions envisageables

- **Titre de section pour les DOCX** : remonter le dernier titre (style Heading)
  avant le chunk et l'afficher à la place du numéro de paragraphe
  (`« 5.1 Règles de transformation »`) — bien plus parlant qu'un `§ 278`.
- **Surlignage à l'ouverture** : utiliser `char_start` / `char_end` pour ouvrir
  le document en positionnant la vue sur le passage.
- **Page + position pour les PDF** : accessible via `pdfplumber` (coordonnées des
  blocs), au prix d'une dépendance supplémentaire.
- Voir aussi [benchmark-ingestion.md](benchmark-ingestion.md) : **Docling**
  fournirait nativement une structure hiérarchique (titres, sections, tableaux)
  qui rendrait ces repères beaucoup plus riches.
