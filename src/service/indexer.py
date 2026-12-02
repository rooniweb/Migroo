"""Service d'indexation réutilisable (CLI, API, indexation personnelle).

Factorise le pipeline parse → chunk → embed → upsert avec un champ `owner` :
  - "global"   : base de connaissances commune (visible par tous)
  - "<login>"  : documents personnels d'un utilisateur (visibles par lui seul)

Le suivi de progression est exposé via `index_status(owner)` pour l'UI.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..ingest.parsers import parse_file, compute_file_hash, PARSERS
from ..ingest.chunker import chunk_document

# owner -> état de la dernière indexation
_status: Dict[str, Dict] = {}
_lock = threading.Lock()


def index_status(owner: str) -> Dict:
    return _status.get(owner, {"state": "idle"})


def _set_status(owner: str, **kw) -> None:
    with _lock:
        _status[owner] = {**_status.get(owner, {}), **kw, "updated": time.time()}


def collect_files(directory: Path, extensions: List[str]) -> List[Path]:
    """Fichiers indexables d'un répertoire (récursif, extensions supportées)."""
    exts = {e.lower() for e in extensions} & set(PARSERS.keys())
    files: List[Path] = []
    for p in sorted(directory.rglob("*")):
        if p.is_file() and p.suffix.lower() in exts:
            files.append(p)
    return files


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def filter_hashes_under_roots(hashes: Dict[str, str], roots: List[Path]) -> Dict[str, str]:
    """Ne garde que les entrées dont le chemin est sous un des `roots` donnés.

    Sert à limiter la détection des fichiers "disparus" au périmètre
    effectivement scanné : sans ça, indexer un seul sous-dossier (`--path`
    en CLI, ou l'ajout d'un répertoire personnel) ferait passer tous les
    fichiers des AUTRES sources pour "supprimés" et les effacerait à tort.
    """
    return {
        path: h for path, h in hashes.items()
        if any(_is_relative_to(Path(path), root) for root in roots)
    }


def diff_files(
    files: List[Path], existing_hashes: Dict[str, str]
) -> Tuple[List[Tuple[Path, str]], List[str], int]:
    """Compare des fichiers scannés à l'empreinte déjà indexée.

    Retourne :
      - `to_process` : [(path, nouveau_hash)] — fichiers nouveaux ou modifiés,
        à (ré)indexer
      - `removed` : chemins présents dans l'index mais absents du scan actuel
      - `unchanged_count` : nombre de fichiers identiques, ignorés
    """
    current: Dict[str, str] = {}
    to_process: List[Tuple[Path, str]] = []
    unchanged_count = 0
    for p in files:
        file_hash = compute_file_hash(p)
        current[str(p)] = file_hash
        if existing_hashes.get(str(p)) == file_hash:
            unchanged_count += 1
        else:
            to_process.append((p, file_hash))
    removed = [p for p in existing_hashes if p not in current]
    return to_process, removed, unchanged_count


def index_directory(
    directory: Path,
    source_name: str,
    owner: str,
    cfg,
    store,
    embedder,
    reset_owner: bool = False,
) -> Tuple[int, int]:
    """Indexe un répertoire pour un propriétaire. Retourne (fichiers scannés,
    chunks nouvellement indexés dans CET appel — pas le total cumulé).

    Incrémental par défaut : un fichier dont l'empreinte de contenu n'a pas
    changé depuis la dernière fois n'est ni re-parsé ni ré-embeddé. Les
    fichiers disparus du répertoire sont purgés de l'index.

    `reset_owner=True` supprime d'abord TOUS les chunks existants de ce
    owner (ré-indexation complète volontaire, ex. après un changement de
    config de chunking).
    """
    directory = Path(directory)
    _set_status(owner, state="running", step="scan", directory=str(directory))

    if reset_owner and owner != "global":
        delete_owner(store, owner)

    files = collect_files(directory, cfg.extensions)

    existing_hashes = {} if reset_owner else filter_hashes_under_roots(
        store.get_indexed_file_hashes(owner=owner), [directory],
    )
    to_process, removed, unchanged_count = diff_files(files, existing_hashes)

    _set_status(
        owner, step="parse",
        files_total=len(to_process), files_done=0,
        files_skipped=unchanged_count, files_removed=len(removed),
    )

    for old_path in removed:
        store.delete_by_source_path(old_path, owner=owner)

    all_chunks = []
    for i, (path, file_hash) in enumerate(to_process, 1):
        store.delete_by_source_path(str(path), owner=owner)  # no-op si fichier nouveau
        doc = parse_file(path, source_name=source_name)
        if doc is not None:
            doc.metadata["owner"] = owner
            doc.metadata["file_hash"] = file_hash
            all_chunks.extend(chunk_document(
                doc,
                chunk_size=cfg.chunking["chunk_size"],
                chunk_overlap=cfg.chunking["chunk_overlap"],
            ))
        _set_status(owner, files_done=i)

    children = [c for c in all_chunks if not c.is_parent]
    parents = [c for c in all_chunks if c.is_parent]
    _set_status(owner, step="embed", chunks_total=len(children))

    if children:
        child_vectors = embedder.embed([c.text for c in children], batch_size=16)
        parent_vectors = np.zeros((len(parents), embedder.dim), dtype=np.float32)
        parent_vectors[:, 0] = 1.0
        _set_status(owner, step="upsert")
        store.upsert_chunks(children, child_vectors)
        store.upsert_chunks(parents, parent_vectors)

    _set_status(owner, state="done", step="done",
                files=len(files), chunks=len(children),
                files_skipped=unchanged_count, files_removed=len(removed))
    return len(files), len(children)


def delete_owner(store, owner: str) -> None:
    """Supprime tous les chunks d'un propriétaire (jamais 'global' par accident)."""
    if owner == "global":
        raise ValueError("Refus : suppression de la base globale via delete_owner")
    from qdrant_client.models import Filter, FieldCondition, MatchValue, FilterSelector
    store.client.delete(
        collection_name=store.collection,
        points_selector=FilterSelector(
            filter=Filter(must=[FieldCondition(key="owner", match=MatchValue(value=owner))])
        ),
    )


def index_directory_async(
    directory: Path, source_name: str, owner: str, cfg, store, embedder,
    on_done=None, reset_owner: bool = True,
) -> None:
    """Lance l'indexation dans un thread (l'API reste réactive)."""
    def _run():
        try:
            index_directory(directory, source_name, owner, cfg, store, embedder,
                            reset_owner=reset_owner)
            if on_done:
                on_done()
        except Exception as e:  # noqa: BLE001 — remonté à l'UI via le statut
            _set_status(owner, state="error", error=str(e))

    threading.Thread(target=_run, daemon=True).start()


def chunks_by_owner(store) -> Dict[str, int]:
    """Répartition des chunks (children) par propriétaire — pour l'admin."""
    counts: Dict[str, int] = {}
    for c in store.list_all_children():
        owner = c.get("payload", {}).get("owner", "global")
        counts[owner] = counts.get(owner, 0) + 1
    return counts
