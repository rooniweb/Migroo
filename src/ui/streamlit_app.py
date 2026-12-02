"""Interface Streamlit pour Migroo Local — démo + transparence pipeline.

Lancement :
    streamlit run src/ui/streamlit_app.py

Ce module CONSOMME l'existant (Config, get_embedder, VectorStore, HybridRetriever, generate_stream).
Il ne modifie ni n'importe rien à l'envers : zéro impact sur l'archi.
"""
from __future__ import annotations
import os
import sys
import time
from pathlib import Path
from typing import List, Dict, Any

# Racine projet dans sys.path AVANT tout import de src (cas `streamlit run` direct).
_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# Configuration runtime centralisée : UTF-8 + proxy (localhost direct + proxy
# système Windows propagé) + HuggingFace offline.
from src.runtime_setup import configure
configure()

# IMPORTANT (Windows) : importer torch AVANT streamlit.
# Streamlit (via pyarrow/numpy) charge des DLL natives qui entrent en conflit
# avec c10.dll de PyTorch si torch est importé après → OSError WinError 1114.
# Charger torch en premier réserve correctement ses DLL natives.
import torch  # noqa: F401  (import volontaire pour fixer l'ordre de chargement DLL)

import streamlit as st

# --- Charger .env (mêmes règles que cli.py) avant tout import qui dépend des clés ---
def _load_dotenv():
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

_load_dotenv()

# Imports projet (après le .env ; racine déjà ajoutée au sys.path en tête de fichier)
from src.config import Config
from src.index.embedder import get_embedder
from src.index.store import VectorStore
from src.retrieve.hybrid import HybridRetriever
from src.generate.llm import generate_stream, _build_user_prompt, SYSTEM_PROMPT

# Observabilité (optionnelle, additive). Import sûr : dégrade en no-op si Phoenix absent.
from src.observability import (
    init_phoenix, phoenix_url, is_enabled,
    traced_retrieve, traced_generate_stream, traced_query_span,
)


# =========================================================================
# Setup page
# =========================================================================
st.set_page_config(page_title="Migroo — Sonatel", page_icon="🟠", layout="wide")

# --- Charte graphique Sonatel (groupe Orange) ---------------------------------
# Palette : Orange #FF7900 (primaire), Noir #000000, Blanc #FFFFFF, gris #F4F4F4.
SONATEL_ORANGE = "#FF7900"
SONATEL_BLACK = "#000000"
SONATEL_GREY = "#F4F4F4"

st.markdown(
    f"""
    <style>
      /* Typo & accents généraux */
      .small  {{font-size: 0.85em; color: #666;}}
      .score  {{font-family: monospace; color: {SONATEL_ORANGE}; font-weight: 600;}}
      .src    {{font-family: monospace; font-size: 0.85em; color: #555;}}
      .badge  {{display:inline-block; padding:2px 8px; border-radius:4px;
                background:{SONATEL_ORANGE}; color:#fff; font-size:0.75em; font-weight:600;}}

      /* Boutons : noir Orange-style, accent orange au survol */
      .stButton > button {{
          border: 2px solid {SONATEL_BLACK}; border-radius: 4px;
          background: {SONATEL_BLACK}; color: #fff; font-weight: 600;
      }}
      .stButton > button:hover {{
          border-color: {SONATEL_ORANGE}; background: {SONATEL_ORANGE}; color: #000;
      }}

      /* Bannière de marque (carré orange = signature Orange/Sonatel) */
      .sonatel-header {{
          display:flex; align-items:center; gap:14px;
          padding:14px 18px; margin-bottom:8px;
          background:{SONATEL_BLACK}; border-radius:6px;
      }}
      .sonatel-square {{
          width:42px; height:42px; background:{SONATEL_ORANGE};
          border-radius:4px; display:flex; align-items:center; justify-content:center;
          font-size:24px;
      }}
      .sonatel-title {{color:#fff; font-size:1.45em; font-weight:800; line-height:1.1; margin:0;}}
      .sonatel-sub   {{color:{SONATEL_ORANGE}; font-size:0.8em; font-weight:600;
                       letter-spacing:0.5px; text-transform:uppercase; margin:0;}}

      /* Accent orange sur les onglets sélectionnés */
      .stTabs [aria-selected="true"] {{color:{SONATEL_ORANGE} !important;}}
      .stTabs [data-baseweb="tab-highlight"] {{background-color:{SONATEL_ORANGE} !important;}}
    </style>
    """,
    unsafe_allow_html=True,
)


def sonatel_header():
    """Bannière de marque Sonatel (carré orange + titre)."""
    st.markdown(
        """
        <div class="sonatel-header">
          <div class="sonatel-square">🧠</div>
          <div>
            <p class="sonatel-sub">Sonatel · Mémoire augmentée</p>
            <p class="sonatel-title">Migroo</p>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# =========================================================================
# Resources cachés (singleton à travers les rerun Streamlit)
# =========================================================================
@st.cache_resource(show_spinner="Chargement de Migroo (config + embedder + store)...")
def load_pipeline(config_path: str = None):
    if config_path is None:
        # Chercher config.yaml à la racine du projet
        config_path = str(Path(__file__).resolve().parents[2] / "config.yaml")
    cfg = Config.load(config_path)
    embedder = get_embedder(
        model_name=cfg.embedder["model"],
        device=cfg.embedder.get("device", "cpu"),
    )
    store = VectorStore(
        path=cfg.vector_store.get("path", "./data/qdrant"),
        collection=cfg.vector_store["collection"],
        dim=embedder.dim,
        url=cfg.vector_store.get("url"),
        api_key=cfg.vector_store.get("api_key"),
    )
    retriever = HybridRetriever(store, embedder)
    retriever.build_bm25()
    return cfg, embedder, store, retriever


def _approx_tokens(text: str) -> int:
    """Estimation rapide ~4 chars/token (sans dépendance tiktoken)."""
    return max(1, len(text) // 4)


@st.cache_data(show_spinner="Inventaire de la base de connaissances...")
def list_indexed_documents(_store, _cache_key: int):
    """Agrège les chunks par fichier source pour lister les documents indexés.

    Lecture seule via l'API publique existante (`list_all_children`). N'altère
    pas le cœur. `_cache_key` (ex. store.count()) invalide le cache si l'index change.
    """
    children = _store.list_all_children()
    docs: Dict[str, Dict[str, Any]] = {}
    for c in children:
        p = c.get("payload", {})
        path = p.get("source_path", "?")
        if path not in docs:
            docs[path] = {"source_name": p.get("source_name", "?"), "chunks": 0}
        docs[path]["chunks"] += 1

    rows = []
    for path, info in sorted(docs.items(), key=lambda kv: kv[0].lower()):
        pp = Path(path)
        rows.append({
            "Fichier": pp.name,
            "Type": pp.suffix.lower().lstrip(".") or "?",
            "Source": info["source_name"],
            "Chunks": info["chunks"],
            "Répertoire": str(pp.parent),
            "Chemin complet": path,
        })
    return rows


@st.cache_resource(show_spinner="Connexion à Phoenix (observabilité)...")
def _init_phoenix_once():
    """Connecte le traçage au serveur Phoenix une seule fois pour la session."""
    return init_phoenix(endpoint="http://localhost:6006", project_name="migroo-local")


# =========================================================================
# Sidebar : stats & config
# =========================================================================
def sidebar(cfg, embedder, store):
    st.sidebar.title("🧠 Migroo Local")
    st.sidebar.caption("Mémoire individuelle augmentée")

    st.sidebar.subheader("📊 Index")
    st.sidebar.metric("Chunks en base", store.count())
    st.sidebar.metric("Sources configurées", len(cfg.sources))

    st.sidebar.subheader("⚙️ Pipeline actif")
    st.sidebar.markdown(
        f"""
        - **Embedder** : `{cfg.embedder.get('provider','local')} / {cfg.embedder['model']}` ({embedder.dim}d)
        - **Vector store** : `{cfg.vector_store['type']}` (`{cfg.vector_store['collection']}`)
        - **LLM** : `{cfg.llm.get('provider','?')} / {cfg.llm.get('model','?')}`
        - **Retrieval** : dense={cfg.retrieval['top_k_dense']}, bm25={cfg.retrieval['top_k_bm25']}, final={cfg.retrieval['top_k_final']}
        """
    )

    st.sidebar.subheader("📁 Sources")
    for s in cfg.sources:
        tag = f" [{s.type}]" if s.type else ""
        st.sidebar.markdown(f"- **{s.name}**{tag}<br><span class='src'>{s.path}</span>", unsafe_allow_html=True)

    st.sidebar.subheader("🔭 Observabilité (Phoenix)")
    enable = st.sidebar.checkbox(
        "Activer le traçage RAG", value=False,
        help="Trace chaque requête (retrieval + LLM) dans Phoenix. 100% local.",
    )
    if enable:
        _init_phoenix_once()
        if is_enabled():
            url = phoenix_url() or "http://localhost:6006"
            st.sidebar.success("Traçage actif")
            st.sidebar.markdown(f"[🔗 Ouvrir l'UI Phoenix]({url})")
        else:
            st.sidebar.warning(
                "Phoenix non installé.\n\n"
                "`pip install -r requirements-observability.txt`"
            )

    if "history" not in st.session_state:
        st.session_state.history = []
    if st.sidebar.button("🗑️ Vider l'historique"):
        st.session_state.history = []
        st.rerun()


# =========================================================================
# Pipeline avec instrumentation (n'altère pas le code source)
# =========================================================================
def _contextual_query(question: str, chat_history: List[Dict]) -> str:
    """Enrichit la requête de retrieval pour les questions de suivi.

    Une question courte type « quelles sont les personnes devant les traiter ? »
    ne contient pas le sujet (ex. Go2run) : seule, elle récupère de mauvais chunks.
    On lui adjoint la dernière question utilisateur pour garder le sujet.
    """
    if len(question) >= 80:
        return question  # question longue = autoportante
    prev_users = [m["content"] for m in chat_history if m["role"] == "user"]
    if not prev_users:
        return question
    return f"{prev_users[-1]} {question}"


def run_pipeline_traced(question: str, cfg, embedder, store, retriever, retrieval_query: str = None):
    """Exécute retrieval + génération en collectant la trace pour la UI."""
    trace: Dict[str, Any] = {}
    rq = retrieval_query or question

    # --- Retrieval dense ---
    t0 = time.time()
    qvec = embedder.embed_one(rq)
    dense = store.search(qvec, top_k=cfg.retrieval["top_k_dense"], only_children=True)
    trace["dense"] = {
        "latency_ms": int((time.time() - t0) * 1000),
        "results": [{"score": r["score"], "text": r["text"][:200], "source": r["source_name"], "path": r["source_path"]} for r in dense],
    }

    # --- BM25 (via retriever interne) ---
    t1 = time.time()
    bm25_raw = retriever._search_bm25(rq, top_k=cfg.retrieval["top_k_bm25"]) if hasattr(retriever, "_search_bm25") else []
    trace["bm25"] = {
        "latency_ms": int((time.time() - t1) * 1000),
        "results": [{"score": r["score"], "text": r["text"][:200], "source": r.get("source_name","?"), "path": r.get("source_path","")} for r in bm25_raw],
    }

    # --- Fusion finale (RRF + parents) via la méthode officielle ---
    # traced_retrieve = passthrough si Phoenix désactivé, sinon émet un span RETRIEVER.
    t2 = time.time()
    chunks = traced_retrieve(
        retriever,
        rq,
        top_k_dense=cfg.retrieval["top_k_dense"],
        top_k_bm25=cfg.retrieval["top_k_bm25"],
        top_k_final=cfg.retrieval["top_k_final"],
    )
    trace["fusion"] = {
        "latency_ms": int((time.time() - t2) * 1000),
        "kept": len(chunks),
    }

    # --- Prompt final ---
    user_prompt = _build_user_prompt(question, chunks)
    full_prompt = SYSTEM_PROMPT + "\n\n" + user_prompt
    trace["prompt"] = {
        "system": SYSTEM_PROMPT,
        "user": user_prompt,
        "tokens_in_estimated": _approx_tokens(full_prompt),
    }

    return chunks, trace


# =========================================================================
# Page principale
# =========================================================================
def main():
    cfg, embedder, store, retriever = load_pipeline()
    sidebar(cfg, embedder, store)

    sonatel_header()
    st.caption("Réponses sourcées + transparence totale du pipeline RAG")

    # --- 📚 Base de connaissances : tous les documents réellement indexés ---
    docs = list_indexed_documents(store, store.count())
    total_chunks = sum(d["Chunks"] for d in docs)
    with st.expander(f"📚 Base de connaissances — {len(docs)} documents indexés ({total_chunks} chunks)"):
        st.caption(
            "Transparence : liste exhaustive des fichiers présents dans l'index "
            "vectoriel. Chaque réponse ne peut citer QUE ces documents."
        )
        if docs:
            st.dataframe(
                docs,
                width="stretch",
                hide_index=True,
                column_config={
                    "Chemin complet": st.column_config.TextColumn("Chemin complet", width="large"),
                    "Chunks": st.column_config.NumberColumn("Chunks", help="Nombre de morceaux (children) indexés"),
                },
            )
        else:
            st.warning("Aucun document indexé. Lance d'abord `python -m src.cli index`.")

    # --- Historique ---
    for msg in st.session_state.get("history", []):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("sources"):
                with st.expander(f"📎 {len(msg['sources'])} sources"):
                    for i, s in enumerate(msg["sources"], 1):
                        st.markdown(
                            f"**[{i}] {Path(s['source_path']).name}**  "
                            f"<span class='small'>(score {s['score']:.3f}, {s['source_name']})</span><br>"
                            f"<span class='src'>{s['source_path']}</span>",
                            unsafe_allow_html=True,
                        )

    # --- Input ---
    question = st.chat_input("Pose ta question...")
    if not question:
        st.info("👋 Pose ta première question dans la zone en bas. Exemple : *« Quels sont les points clés du projet de migration ? »*")
        return

    # User msg
    with st.chat_message("user"):
        st.markdown(question)
    st.session_state.history.append({"role": "user", "content": question})

    # --- Historique conversationnel (suivi du contexte entre questions) ---
    # Derniers échanges role/content, SANS la question courante (déjà ajoutée).
    chat_history = [
        {"role": m["role"], "content": m["content"]}
        for m in st.session_state.history[:-1]
    ][-6:]
    retrieval_query = _contextual_query(question, chat_history)

    # --- Run pipeline (englobé dans le span racine Phoenix si traçage actif) ---
    with traced_query_span(question):
        with st.spinner("🔍 Recherche dans tes documents..."):
            chunks, trace = run_pipeline_traced(
                question, cfg, embedder, store, retriever,
                retrieval_query=retrieval_query,
            )

        # --- Réponse streamée ---
        with st.chat_message("assistant"):
            placeholder = st.empty()
            full = ""
            t_gen = time.time()
            # traced_generate_stream = passthrough si Phoenix off, sinon span LLM.
            for token in traced_generate_stream(question, chunks, cfg.llm, history=chat_history):
                full += token
                placeholder.markdown(full + "▌")
            latency_gen = int((time.time() - t_gen) * 1000)
            placeholder.markdown(full)

            # Petite barre de stats sous la réponse
            cols = st.columns(4)
            cols[0].metric("⏱ Retrieval", f"{trace['dense']['latency_ms']+trace['bm25']['latency_ms']+trace['fusion']['latency_ms']} ms")
            cols[1].metric("⏱ Génération", f"{latency_gen} ms")
            cols[2].metric("📥 Tokens in (~)", trace["prompt"]["tokens_in_estimated"])
            cols[3].metric("📤 Tokens out (~)", _approx_tokens(full))

            # Sources
            with st.expander(f"📎 {len(chunks)} sources"):
                for i, s in enumerate(chunks, 1):
                    st.markdown(
                        f"**[{i}] {Path(s['source_path']).name}**  "
                        f"<span class='small'>(score {s['score']:.3f}, {s['source_name']})</span><br>"
                        f"<span class='src'>{s['source_path']}</span>",
                        unsafe_allow_html=True,
                    )

            # 🔬 Pipeline trace (le clou de la démo)
            with st.expander("🔬 Voir le pipeline complet (transparence RAG)"):
                tab1, tab2, tab3, tab4 = st.tabs(["🎯 Dense", "🔤 BM25", "🔀 Fusion RRF", "📝 Prompt LLM"])

                with tab1:
                    st.caption(f"Recherche vectorielle — {trace['dense']['latency_ms']} ms — {len(trace['dense']['results'])} candidats")
                    for j, r in enumerate(trace["dense"]["results"], 1):
                        st.markdown(f"**#{j}** <span class='score'>score={r['score']:.4f}</span> "
                                    f"<span class='badge'>{r['source']}</span><br>"
                                    f"<span class='src'>{Path(r['path']).name}</span>", unsafe_allow_html=True)
                        st.code(r["text"], language="text")

                with tab2:
                    st.caption(f"Recherche lexicale — {trace['bm25']['latency_ms']} ms — {len(trace['bm25']['results'])} candidats")
                    for j, r in enumerate(trace["bm25"]["results"], 1):
                        st.markdown(f"**#{j}** <span class='score'>score={r['score']:.4f}</span> "
                                    f"<span class='badge'>{r['source']}</span><br>"
                                    f"<span class='src'>{Path(r['path']).name}</span>", unsafe_allow_html=True)
                        st.code(r["text"], language="text")

                with tab3:
                    st.caption(f"Reciprocal Rank Fusion + remontée aux parents — {trace['fusion']['latency_ms']} ms")
                    st.success(f"✅ {trace['fusion']['kept']} chunks finaux retenus pour le LLM")

                with tab4:
                    st.caption(f"Tokens in estimés : ~{trace['prompt']['tokens_in_estimated']}")
                    st.markdown("**System prompt :**")
                    st.code(trace["prompt"]["system"], language="text")
                    st.markdown("**User prompt (avec contexte injecté) :**")
                    st.code(trace["prompt"]["user"], language="text")

    # Save in history
    st.session_state.history.append({
        "role": "assistant",
        "content": full,
        "sources": chunks,
    })


if __name__ == "__main__":
    main()
