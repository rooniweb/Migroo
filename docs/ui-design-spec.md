# 🎨 Spec UI — Migroo (frontend React)

Spec validée le 2026-06-29. Référence officielle pour l'implémentation du
frontend `web/` (React + Vite + Tailwind). Source de vérité : si ce doc et le
code divergent, c'est le code qu'on aligne, pas le doc qu'on bricole.

> Le contrat d'API correspondant est dans [docs/frontend-api-contract.md](frontend-api-contract.md).
> Cette spec décrit le **rendu**, pas la communication réseau.

---

## 1. Architecture visuelle

**Layout 3 colonnes** (desktop, ≥ 1024 px) :

```
┌─────────────┬──────────────────────────────────┬────────────────────┐
│  HISTORIQUE │           RÉPONSE                │  SOURCES & PIPELINE │
│   (200 px)  │           (flex 1)               │      (250 px)       │
│             │                                  │                     │
│  Migroo 🟠  │  Onglets · Modèle LLM            │  📎 3 sources       │
│  + Nouvelle │  Question (h1)                   │  Carte source 1     │
│  + Recherche│  RÉPONSE                         │  Carte source 2     │
│  Aujourd'hui│   Texte + pilules `①nom-source`  │  Carte source 3     │
│  Cette sem. │  Métriques · 👍 👎               │                     │
│  Plus ancien│  Relances suggérées              │  PIPELINE           │
│             │                                  │  Dense  38ms · 20   │
│  👤 Profil  │  Composeur arrondi               │  BM25   2ms · 18    │
└─────────────┴──────────────────────────────────┴────────────────────┘
```

Mobile (< 1024 px) : sidebar gauche en **drawer** (déclenchée par burger),
tiroir droit en **fond** (déclenché par lien `Sources` sous la réponse).

---

## 2. Charte graphique

### 2.1 Couleurs Sonatel

| Token | Hex | Usage |
|---|---|---|
| `--mg-orange` | `#FF7900` | Accents, focus, indices, boutons d'envoi |
| `--mg-orange-bg` | `#FFF3E8` | Fond des pilules de citation |
| `--mg-orange-border` | `#FFD9B3` | Bord des pilules |
| `--mg-orange-text` | `#A04A00` | Texte des pilules (lisible sur orange clair) |
| `--mg-black` | `#000000` | Boutons primaires, composeur |
| `--mg-ink` | `#111111` | Texte principal |
| `--mg-grey-bg` | `#FAFAFA` | Fond sidebar + tiroir |
| `--mg-grey-soft` | `#F4F4F4` | Badges secondaires |
| `--mg-border` | `rgba(0,0,0,0.08)` | Hairlines |
| `--mg-muted` | `#8A8A8A` | Sous-titres, métadonnées |
| `--mg-green` | `#3ECF8E` | Statut « prêt » (pastille modèle) |

### 2.2 Typographie

- **Police** : `Inter` (Google Fonts en prod : `@fontsource/inter`).
- **Stack fallback** : `'Inter', -apple-system, BlinkMacSystemFont, system-ui, sans-serif`.
- **Mono** : `JetBrains Mono` (latences pipeline, identifiants). Fallback `ui-monospace`.
- **Poids** : 400 régulier, 500 moyen, 600 semi-gras. **Jamais 700+** (trop lourd sur Sonatel).
- **Letter-spacing** : `-0.02em` sur titres, `-0.01em` sur éléments dense (sidebar), `-0.005em` sur corps.
- **Sentence case** partout (titres, boutons, labels). Section labels en MAJUSCULES + tracking `0.05em`.

### 2.3 Échelle de tailles

| Élément | Taille | Poids | Line-height |
|---|---|---|---|
| Titre question (h1) | 22 px | 600 | 1.3 |
| Corps réponse | 15 px | 400 | 1.85 |
| Texte sidebar / cartes | 13 px | 400-500 | 1.4 |
| Métriques (1.5 s · 210 tokens) | 13 px | 500 | — |
| Section labels (AUJOURD'HUI…) | 11 px | 600 | — |
| Pilule citation **et** badge source | 10 px texte / **9 px numéro 700** | 600 | 1.4 |
| Sources : titre | 13 px | 500 | 1.4 |
| Sources : extrait | 12 px | 400 | 1.5 |
| Pipeline : libellé | 12 px | 400 | — |
| Pipeline : valeurs mono | 11 px | 400 | — |

### 2.4 Radius

| Composant | Radius |
|---|---|
| Boutons rectangulaires | 8-9 px |
| Cartes sources, relances suggérées | 9-10 px |
| Pilules de citation | 7 px |
| Numéro intégré dans la pilule | 3 px |
| Badges (modèle, compteur) | 14 px (pleinement arrondi) |
| Composeur (zone de question) | 24 px |
| Bouton d'envoi (rond) | 50% |

---

## 3. Composants clés

### 3.1 Pilule de citation `[N] nom-source`

**Forme** : pilule arrondie 7 px contenant un mini-numéro orange à gauche et le
nom de source slugifié à droite.

```html
<span class="citation">
  <span class="citation-num">1</span>liste-tache-go2run
</span>
```

- Le numéro `1` (background `#FF7900`, texte `#111`, radius 3 px, 9 px 700)
  est cohérent avec le numéro affiché dans la carte source (tiroir droit) →
  l'utilisateur peut faire le lien instantanément.
- Quand plusieurs passages du même document soutiennent la phrase :
  `[N] nom-source +M` (où M = chunks supplémentaires).
- **Cliquable** : `onClick` → scroll vers la carte source + highlight 800 ms.
- **Pas plus de 2 pilules par phrase**. Au-delà : remplacer par `(+N sources)`
  unique qui ouvre le tiroir au clic.

### 3.2 Règles de slugification (nom de source)

À calculer côté **backend** dans le JSON renvoyé par `/api/ask` → ajouter un
champ `slug` à chaque source.

```python
def slugify_source(filename: str) -> str:
    # 1) retirer extension
    name = Path(filename).stem
    # 2) translit + lowercase
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    # 3) non-alphanum → tiret
    name = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    # 4) tronquer à ~25 chars sur frontière "-"
    if len(name) > 25:
        name = name[:25].rsplit("-", 1)[0] or name[:25]
    return name
```

Exemples :
| Fichier | Slug |
|---|---|
| `Liste_Tache_Go2Run_V1.pdf` | `liste-tache-go2run-v1` |
| `Strategie_Migration_SI_Commercial_v2.docx` | `strategie-migration` |
| `CR-Séance sur la gestion des utilisateurs....docx` | `cr-seance-sur-la-gestion` |

**Collisions** (2 docs même slug) : suffixer `-2`, `-3`…

### 3.3 Carte source (tiroir droit)

```
┌────────────────────────────────┐
│ [1] liste-tache-go2run         │  ← même pilule que dans le texte
│ Migration SI commercial —        │  ← titre du passage (13 px / 500)
│ Dérangements                   │
│ Relance du processus depuis…   │  ← extrait (12 px, color #555)
└────────────────────────────────┘
```

### 3.4 Composeur (zone de question)

- Bordure noire 2 px, radius 24 px (pleinement arrondi).
- Hauteur ~52 px. Texte 14 px, placeholder gris.
- Bouton d'envoi : cercle 32 px orange, icône flèche haut noire.
- Optionnel : bouton « 📎 Fichier » (gris clair, à gauche du bouton d'envoi).

### 3.5 Composants UI (récap)

| Composant | Description | Path React proposé |
|---|---|---|
| `<Topbar>` | Onglets Réponse/Documents/Pipeline + badge modèle | `components/Topbar.tsx` |
| `<HistorySidebar>` | Sidebar gauche : logo + nouvelle + recherche + sections + profil | `components/HistorySidebar.tsx` |
| `<Conversation>` | Liste des échanges (question + réponse) | `components/Conversation.tsx` |
| `<Answer>` | Bloc réponse avec citations inline | `components/Answer.tsx` |
| `<CitationPill>` | Pilule `[N] nom-source` | `components/CitationPill.tsx` |
| `<MetricsBar>` | Latences, tokens, copier, régénérer, 👍👎 | `components/MetricsBar.tsx` |
| `<SuggestedFollowups>` | Cartes de relances suggérées | `components/SuggestedFollowups.tsx` |
| `<Composer>` | Zone de question arrondie | `components/Composer.tsx` |
| `<SourcesDrawer>` | Tiroir droit : cartes sources + pipeline | `components/SourcesDrawer.tsx` |
| `<SourceCard>` | Une carte source avec pilule numéroté | `components/SourceCard.tsx` |
| `<PipelinePanel>` | Mini-récap latences dense/BM25/RRF | `components/PipelinePanel.tsx` |

---

## 4. Stack technique frontend

```
web/
├── index.html
├── package.json
├── vite.config.ts
├── tailwind.config.ts          ← tokens Sonatel (mg-orange, mg-orange-bg, …)
├── tsconfig.json
└── src/
    ├── main.tsx
    ├── App.tsx
    ├── api/
    │   ├── client.ts            ← fetch typé : health, stats, documents
    │   ├── ask.ts               ← EventSource (SSE) pour /api/ask
    │   └── types.ts             ← types du contrat
    ├── components/              ← composants ci-dessus
    ├── theme/
    │   └── tokens.css           ← variables CSS Sonatel
    └── lib/
        └── slug.ts              ← (cohérence avec backend)
```

**Dépendances minimales** :
- `react`, `react-dom`
- `vite`, `@vitejs/plugin-react`, `typescript`
- `tailwindcss`, `postcss`, `autoprefixer`
- `@fontsource/inter`, `@fontsource/jetbrains-mono`
- `@tabler/icons-react` (pour les icônes utilisées dans les mockups)

Pas de framework UI lourd (shadcn/ui possible si besoin, mais nos composants
sont simples → inutile au démarrage).

---

## 5. États à prévoir

| État | Comportement |
|---|---|
| Chargement initial (`/api/health` → `ready: false`) | Skeleton sur les 3 colonnes, badge LLM en gris « démarrage… » |
| Question en cours (SSE actif) | Composeur disabled, bouton d'envoi en spinner, réponse streame token par token, pilules apparaissent après l'événement `sources` |
| Réponse terminée | Métriques apparaissent, relances suggérées s'affichent, composeur réactivé |
| Erreur (réseau / LLM) | Bloc `<ErrorBanner>` au-dessus de la réponse incomplète, bouton « Régénérer » |
| Aucun document indexé (`/api/documents` vide) | Onglet « Documents » avec écran vide + CTA `python -m src.cli index` |
| Pas d'historique | Section vide avec « Pose ta première question » |

---

## 6. Accessibilité

- Contraste : tout texte sur fond clair ≥ AA (les valeurs ci-dessus passent).
- `aria-label` sur tous les boutons icône uniquement (Copier, Régénérer, 👍, 👎,
  toggle sidebar).
- Citations : `<a href="#source-N" aria-label="Source N : nom-source">` (pas
  juste un `<span>` cliquable).
- Focus visible : ring orange 2 px sur tous les éléments interactifs.
- Navigation clavier : ⬆/⬇ dans l'historique, `Enter` pour ouvrir une
  conversation, `/` pour focus la barre de recherche, `Esc` pour fermer le tiroir.

---

## 7. Roadmap d'implémentation

1. **Scaffold** : `web/` + Vite + Tailwind + tokens Sonatel + Inter.
2. **Client API** : `api/client.ts` (fetch) + `api/ask.ts` (SSE) typés.
3. **Layout vide** : 3 colonnes, topbar, composeur (pas de logique).
4. **Première réponse** : `<Answer>` + `<CitationPill>` branchés sur SSE réel.
5. **Sidebar gauche** : historique stocké en `localStorage` (multi-utilisateurs
   plus tard, via API serveur).
6. **Tiroir droit** : `<SourceCard>` + `<PipelinePanel>` branchés sur les
   événements `sources` et `trace`.
7. **Polissage** : états chargement/erreur, transitions, mobile.

Streamlit reste vivant pendant toute cette migration (cf. `docs/frontend-api-contract.md`
§ « Trajectoire de remplacement progressif »). On éteint Streamlit le jour où
le `web/` couvre 100 % des fonctionnalités.
