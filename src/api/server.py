"""Serveur FastAPI : expose le pipeline RAG de Migroo en REST + SSE.

Endpoints :
  GET  /api/health           → état du service
  GET  /api/stats            → stats index + config active du pipeline
  GET  /api/documents        → liste des documents réellement indexés (transparence)
  GET  /api/ask?q=...        → streaming SSE : trace, sources, tokens, done
  GET  /                     → frontend statique (dossier frontend/)

Le pipeline est chargé une seule fois au démarrage (lifespan).
"""
from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

import os
import subprocess
import sys

from fastapi import FastAPI, Query, HTTPException, Request, Body
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config
from ..index.embedder import get_embedder
from ..index.store import VectorStore
from ..retrieve.hybrid import HybridRetriever
from ..generate.llm import generate_stream
from .. import auth
from ..service import indexer

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"


class _Pipeline:
    """Conteneur des singletons du pipeline (chargés au démarrage)."""
    cfg: Config = None
    embedder = None
    store: VectorStore = None
    retriever: HybridRetriever = None


P = _Pipeline()


def _load_pipeline():
    cfg = Config.load(str(ROOT / "config.yaml"))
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
    P.cfg, P.embedder, P.store, P.retriever = cfg, embedder, store, retriever


@asynccontextmanager
async def lifespan(app: FastAPI):
    auth.load_users()
    _load_pipeline()
    print("✓ API Migroo prête" + (" (authentification active)" if auth.auth_enabled() else " (mode solo, sans auth)"))
    yield


app = FastAPI(title="Migroo Local API", version="1.0", lifespan=lifespan)


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    """Les fichiers du frontend ne doivent jamais rester en cache navigateur :
    après chaque mise à jour, les utilisateurs voyaient l'ancienne interface
    (symptôme récurrent : « ça ne marche que après Ctrl+F5 »)."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


# =========================================================================
# Helpers
# =========================================================================
def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _aggregate_documents(owner: str | None = None) -> List[Dict[str, Any]]:
    """Regroupe les chunks par fichier source (lecture seule).

    `owner` : si fourni, ne liste que la base globale + les documents de cet
    utilisateur (mêmes règles de visibilité que le retrieval)."""
    children = P.store.list_all_children()
    docs: Dict[str, Dict[str, Any]] = {}
    for c in children:
        p = c.get("payload", {})
        doc_owner = p.get("owner", "global")
        if owner is not None and doc_owner not in ("global", owner):
            continue
        path = p.get("source_path", "?")
        if path not in docs:
            docs[path] = {"source_name": p.get("source_name", "?"), "chunks": 0,
                          "owner": doc_owner}
        docs[path]["chunks"] += 1
    rows = []
    for path, info in sorted(docs.items(), key=lambda kv: kv[0].lower()):
        pp = Path(path)
        rows.append({
            "fichier": pp.name,
            "type": pp.suffix.lower().lstrip(".") or "?",
            "source": info["source_name"],
            "chunks": info["chunks"],
            "repertoire": str(pp.parent),
            "chemin": path,
            "owner": info["owner"],
        })
    return rows


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


# =========================================================================
# Authentification (users.yaml ; mode solo si absent)
# =========================================================================
def _token_from_request(request: Request) -> str | None:
    # Header standard, ou query param pour EventSource (qui ne peut pas
    # envoyer de header personnalisé).
    return request.headers.get("X-Auth-Token") or request.query_params.get("token")


def _current_user(request: Request) -> Dict | None:
    """Utilisateur de la requête. None en mode solo (pas de users.yaml)."""
    if not auth.auth_enabled():
        return None
    user = auth.user_from_token(_token_from_request(request))
    if user is None:
        raise HTTPException(401, "Authentification requise")
    return user


def _require_admin(request: Request) -> Dict | None:
    user = _current_user(request)
    if user is not None and user.get("role") != "admin":
        raise HTTPException(403, "Réservé aux administrateurs")
    return user


def _owner_of(user: Dict | None) -> str | None:
    """Filtre owner pour le retrieval : None en mode solo (pas de filtrage)."""
    return user["login"] if user else None


@app.get("/api/auth-mode")
def auth_mode():
    return {"enabled": auth.auth_enabled()}


@app.post("/api/login")
def api_login(payload: Dict = Body(...)):
    if not auth.auth_enabled():
        raise HTTPException(400, "Authentification désactivée (users.yaml absent)")
    token = auth.login(str(payload.get("login", "")), str(payload.get("password", "")))
    if token is None:
        raise HTTPException(401, "Identifiants invalides")
    user = auth.get_user(str(payload.get("login", "")))
    return {"token": token, "user": auth.public_view(user)}


@app.post("/api/logout")
def api_logout(request: Request):
    token = _token_from_request(request)
    if token:
        auth.logout(token)
    return {"ok": True}


@app.get("/api/me")
def api_me(request: Request):
    user = _current_user(request)
    if user is None:
        return {"anonymous": True}
    return {
        "anonymous": False,
        "user": auth.public_view(user),
        "index_status": indexer.index_status(user["login"]),
    }


# =========================================================================
# Répertoires personnels (indexation privée par utilisateur)
# =========================================================================
def _rebuild_bm25():
    P.retriever.build_bm25()


@app.post("/api/me/sources")
def add_personal_source(request: Request, payload: Dict = Body(...)):
    """Ajoute un répertoire personnel et lance son indexation (owner = login)."""
    user = _current_user(request)
    if user is None:
        raise HTTPException(400, "Mode solo : les répertoires se gèrent dans config.yaml")

    path = Path(str(payload.get("path", ""))).expanduser()
    name = str(payload.get("name") or path.name or "Mes documents")
    if not path.exists() or not path.is_dir():
        raise HTTPException(400, f"Répertoire introuvable : {path}")

    sources = user.setdefault("sources", [])
    if not any(Path(s["path"]) == path for s in sources):
        sources.append({"path": str(path), "name": name})
        auth.save_users()

    indexer.index_directory_async(
        path, name, user["login"], P.cfg, P.store, P.embedder,
        on_done=_rebuild_bm25, reset_owner=False,
    )
    return {"ok": True, "sources": sources, "index_status": indexer.index_status(user["login"])}


@app.post("/api/me/reindex")
def reindex_personal(request: Request):
    """Ré-indexe TOUS les répertoires personnels de l'utilisateur (reset owner)."""
    user = _current_user(request)
    if user is None:
        raise HTTPException(400, "Mode solo : utiliser python -m src.cli index")
    sources = user.get("sources", [])
    if not sources:
        raise HTTPException(400, "Aucun répertoire personnel configuré")

    def _run_all():
        indexer.delete_owner(P.store, user["login"])
        for s in sources:
            indexer.index_directory(
                Path(s["path"]), s.get("name", ""), user["login"],
                P.cfg, P.store, P.embedder, reset_owner=False,
            )
        _rebuild_bm25()

    import threading
    threading.Thread(target=_run_all, daemon=True).start()
    return {"ok": True}


@app.delete("/api/me/sources")
def remove_personal_source(request: Request, path: str = Query(...)):
    """Retire un répertoire personnel (les chunks seront purgés au prochain reindex)."""
    user = _current_user(request)
    if user is None:
        raise HTTPException(400, "Mode solo")
    before = len(user.get("sources", []))
    user["sources"] = [s for s in user.get("sources", []) if s["path"] != path]
    if len(user["sources"]) == before:
        raise HTTPException(404, "Répertoire non trouvé dans tes sources")
    auth.save_users()
    return {"ok": True, "sources": user["sources"],
            "note": "Lance une ré-indexation personnelle pour purger les documents retirés."}


@app.get("/api/me/index-status")
def personal_index_status(request: Request):
    user = _current_user(request)
    owner = user["login"] if user else "global"
    return indexer.index_status(owner)


# =========================================================================
# Administration de la pipeline RAG
# =========================================================================
@app.get("/api/admin/overview")
def admin_overview(request: Request):
    _require_admin(request)
    cfg = P.cfg
    by_owner = indexer.chunks_by_owner(P.store)
    return {
        "chunks_total": P.store.count(),
        "chunks_by_owner": by_owner,
        "users": [auth.public_view(u) for u in auth.all_users()],
        "global_sources": [{"name": s.name, "path": str(s.path)} for s in cfg.sources],
        "pipeline": {
            "embedder": {"model": cfg.embedder["model"], "dim": P.embedder.dim,
                         "device": cfg.embedder.get("device", "cpu")},
            "llm": {"provider": cfg.llm.get("provider"), "model": cfg.llm.get("model")},
            "vector_store": {"mode": "serveur" if cfg.vector_store.get("url") else "embedded",
                             "collection": cfg.vector_store["collection"]},
            "retrieval": cfg.retrieval,
            "chunking": cfg.chunking,
        },
        "index_status": {
            "global": indexer.index_status("global"),
            **{u["login"]: indexer.index_status(u["login"]) for u in auth.all_users()},
        },
    }


@app.post("/api/admin/reindex-global")
def admin_reindex_global(request: Request):
    """Ré-indexe la base COMMUNE (config.yaml → sources) sans toucher aux
    documents personnels des utilisateurs."""
    _require_admin(request)

    def _run():
        from qdrant_client.models import Filter, FieldCondition, MatchValue, FilterSelector
        # Purge uniquement les chunks 'global' (les personnels sont préservés)
        P.store.client.delete(
            collection_name=P.store.collection,
            points_selector=FilterSelector(
                filter=Filter(must=[FieldCondition(key="owner", match=MatchValue(value="global"))])
            ),
        )
        for s in P.cfg.sources:
            indexer.index_directory(
                Path(s.path), s.name, "global", P.cfg, P.store, P.embedder,
                reset_owner=False,
            )
        _rebuild_bm25()

    import threading
    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "note": "Ré-indexation globale lancée (documents personnels préservés)"}


# =========================================================================
# Endpoints REST
# =========================================================================
@app.get("/api/health")
def health():
    return {"status": "ok", "ready": P.cfg is not None}


@app.get("/api/stats")
def stats():
    cfg = P.cfg
    return {
        "chunks": P.store.count(),
        "documents": len(_aggregate_documents()),
        "sources": [
            {"name": s.name, "path": str(s.path), "type": s.type} for s in cfg.sources
        ],
        "embedder": {
            "model": cfg.embedder["model"],
            "dim": P.embedder.dim,
            "device": cfg.embedder.get("device", "cpu"),
        },
        "vector_store": {
            "type": cfg.vector_store.get("type", "qdrant"),
            "collection": cfg.vector_store["collection"],
            "mode": "serveur" if cfg.vector_store.get("url") else "embedded",
        },
        "llm": {
            "provider": cfg.llm.get("provider", "?"),
            "model": cfg.llm.get("model", "?"),
        },
        "retrieval": cfg.retrieval,
    }


@app.post("/api/open")
def open_in_explorer(request: Request, path: str = Query(..., min_length=1)):
    """Ouvre un fichier indexé dans l'explorateur de l'utilisateur.

    Sécurité : on autorise uniquement les chemins dont le PARENT est dans la
    liste des sources de la config (+ les répertoires personnels de
    l'utilisateur connecté). Refuse tout chemin arbitraire.
    """
    user = _current_user(request)
    try:
        target = Path(path).resolve()
    except OSError:
        raise HTTPException(400, f"Chemin invalide : {path}")

    if not target.exists():
        raise HTTPException(404, f"Fichier introuvable : {path}")

    # Whitelist : sources globales + répertoires personnels de l'utilisateur
    allowed_roots = [Path(s.path).resolve() for s in P.cfg.sources]
    if user:
        allowed_roots += [Path(s["path"]).resolve() for s in user.get("sources", [])]
    if not any(_is_under(target, root) for root in allowed_roots):
        raise HTTPException(
            403,
            f"Chemin hors des sources autorisées : {path}. "
            f"Sources : {[str(r) for r in allowed_roots]}"
        )

    try:
        if sys.platform == "win32":
            # Ouvre l'explorateur Windows en sélectionnant le fichier
            subprocess.Popen(["explorer", "/select,", str(target)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])
    except Exception as e:  # pragma: no cover - dépend de l'OS
        raise HTTPException(500, f"Échec d'ouverture : {e}")

    return {"ok": True, "path": str(target)}


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


@app.get("/api/documents")
def documents(request: Request):
    user = _current_user(request)
    docs = _aggregate_documents(owner=_owner_of(user))
    return {
        "count": len(docs),
        "total_chunks": sum(d["chunks"] for d in docs),
        "documents": docs,
    }


# =========================================================================
# Endpoint SSE : question → trace + sources + tokens en streaming
# =========================================================================
def _contextual_query(question: str, chat_history: List[Dict]) -> str:
    """Question de suivi courte → on adjoint la dernière question utilisateur
    pour que le retrieval garde le sujet (ex. « Go2run »)."""
    if len(question) >= 80:
        return question
    prev_users = [m.get("content", "") for m in chat_history if m.get("role") == "user"]
    if not prev_users:
        return question
    return f"{prev_users[-1]} {question}"


@app.get("/api/ask")
def ask(request: Request, q: str = Query(..., min_length=1), history: str = Query(None)):
    cfg = P.cfg
    user = _current_user(request)   # 401 si auth active et token invalide
    owner = _owner_of(user)

    # Historique conversationnel envoyé par le front (JSON [{role, content}, ...])
    chat_history: List[Dict] = []
    if history:
        try:
            parsed = json.loads(history)
            if isinstance(parsed, list):
                chat_history = [
                    {"role": m["role"], "content": str(m["content"])[:4000]}
                    for m in parsed
                    if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content")
                ][-6:]
        except (json.JSONDecodeError, KeyError, TypeError):
            chat_history = []

    rq = _contextual_query(q, chat_history)

    def gen():
        # --- Retrieval dense (pour la trace) ---
        t0 = time.time()
        qvec = P.embedder.embed_one(rq)
        dense = P.store.search(qvec, top_k=cfg.retrieval["top_k_dense"],
                               only_children=True, owner=owner)
        dense_ms = int((time.time() - t0) * 1000)

        # --- BM25 (pour la trace) ---
        t1 = time.time()
        bm25 = P.retriever._search_bm25(rq, top_k=cfg.retrieval["top_k_bm25"], owner=owner) \
            if hasattr(P.retriever, "_search_bm25") else []
        bm25_ms = int((time.time() - t1) * 1000)

        # --- Fusion RRF + parents (résultat final) ---
        t2 = time.time()
        chunks = P.retriever.retrieve(
            rq,
            top_k_dense=cfg.retrieval["top_k_dense"],
            top_k_bm25=cfg.retrieval["top_k_bm25"],
            top_k_final=cfg.retrieval["top_k_final"],
            owner=owner,
        )
        fusion_ms = int((time.time() - t2) * 1000)

        yield _sse("trace", {
            "dense": {
                "latency_ms": dense_ms,
                "results": [
                    {"score": r["score"], "text": r["text"][:240],
                     "source": r["source_name"], "path": r["source_path"]}
                    for r in dense
                ],
            },
            "bm25": {
                "latency_ms": bm25_ms,
                "results": [
                    {"score": r["score"], "text": r["text"][:240],
                     "source": r.get("source_name", "?"), "path": r.get("source_path", "")}
                    for r in bm25
                ],
            },
            "fusion": {"latency_ms": fusion_ms, "kept": len(chunks)},
        })

        yield _sse("sources", [
            {
                "fichier": Path(c["source_path"]).name,
                "score": c["score"],
                "source": c["source_name"],
                "chemin": c["source_path"],
                # Repère de localisation dans le document (p. 3, § 12-15, l. 40-52)
                "emplacement": c.get("locator", ""),
            }
            for c in chunks
        ])

        # --- Génération streamée (avec historique pour le suivi de conversation) ---
        t_gen = time.time()
        full = []
        for token in generate_stream(q, chunks, llm_cfg=cfg.llm, history=chat_history):
            full.append(token)
            yield _sse("token", {"t": token})

        answer = "".join(full)
        yield _sse("done", {
            "retrieval_ms": dense_ms + bm25_ms + fusion_ms,
            "generation_ms": int((time.time() - t_gen) * 1000),
            "tokens_out": _approx_tokens(answer),
        })

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# =========================================================================
# Frontend statique (monté en dernier pour ne pas masquer /api/*)
# =========================================================================
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    @app.get("/")
    def _no_frontend():
        return JSONResponse(
            {"message": "Frontend absent. Crée le dossier frontend/.",
             "api": ["/api/health", "/api/stats", "/api/documents", "/api/ask?q=..."]}
        )
