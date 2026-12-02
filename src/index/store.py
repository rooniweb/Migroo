"""Vector store basé sur Qdrant en mode embedded (fichier local).

Même API que Qdrant serveur → facilitera la migration vers le RAG centralisé
d'un copilote IA d'entreprise plus tard.
"""
from typing import List, Dict, Any
from pathlib import Path
import numpy as np

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, VectorParams, PointStruct, Filter,
    FieldCondition, MatchValue, MatchAny, FilterSelector,
)

from ..ingest.chunker import Chunk


class VectorStore:
    def __init__(
        self,
        path: str = "./data/qdrant",
        collection: str = "migroo_local",
        dim: int = 1024,
        url: str = None,
        api_key: str = None,
    ):
        """Connexion Qdrant.

        - Si `url` est fourni (ex: "http://localhost:6333") → mode serveur
          (active le dashboard web sur /dashboard).
        - Sinon → mode fichier embedded (`path`), rétrocompat.
        """
        if url:
            self.client = QdrantClient(url=url, api_key=api_key)
            print(f"✓ Qdrant connecté en mode serveur : {url}")
        else:
            Path(path).mkdir(parents=True, exist_ok=True)
            self.client = QdrantClient(path=path)
            print(f"✓ Qdrant connecté en mode embedded : {path}")
        self.collection = collection
        self.dim = dim
        self._ensure_collection()

    def _ensure_collection(self):
        collections = [c.name for c in self.client.get_collections().collections]
        if self.collection not in collections:
            self.client.create_collection(
                collection_name=self.collection,
                vectors_config=VectorParams(size=self.dim, distance=Distance.COSINE),
            )
            print(f"✓ Collection '{self.collection}' créée")

    def upsert_chunks(self, chunks: List[Chunk], vectors: np.ndarray):
        """Insère/met à jour une liste de chunks avec leurs vecteurs."""
        assert len(chunks) == len(vectors)
        points = []
        for chunk, vec in zip(chunks, vectors):
            points.append(PointStruct(
                id=chunk.chunk_id if self._is_valid_uuid(chunk.chunk_id) else self._to_int_id(chunk.chunk_id),
                vector=vec.tolist(),
                payload={
                    "text": chunk.text,
                    "parent_id": chunk.parent_id,
                    "source_path": chunk.source_path,
                    "source_name": chunk.source_name,
                    "is_parent": chunk.is_parent,
                    **chunk.metadata,
                },
            ))
        # Batch insertion (Qdrant gère les gros batches tout seul)
        self.client.upsert(collection_name=self.collection, points=points)

    @staticmethod
    def _is_valid_uuid(s: str) -> bool:
        return False  # on utilise des ints

    @staticmethod
    def _to_int_id(s: str) -> int:
        """Convertit un hash hex en entier pour Qdrant."""
        return int(s, 16) % (2**63)

    def search(
        self,
        query_vector: np.ndarray,
        top_k: int = 20,
        only_children: bool = True,
        owner: str = None,
    ) -> List[Dict[str, Any]]:
        """Recherche dense. Ne retourne que les children par défaut (précision).

        `owner` : si fourni, ne retourne que les chunks de la base globale
        (`owner="global"`) ET ceux appartenant à cet utilisateur — jamais ceux
        des autres (confidentialité par construction). None = pas de filtre
        (rétrocompatible, mode solo).
        """
        conditions = []
        if only_children:
            conditions.append(FieldCondition(key="is_parent", match=MatchValue(value=False)))
        if owner:
            conditions.append(FieldCondition(key="owner", match=MatchAny(any=["global", owner])))
        query_filter = Filter(must=conditions) if conditions else None
        response = self.client.query_points(
            collection_name=self.collection,
            query=query_vector.tolist(),
            limit=top_k,
            query_filter=query_filter,
            with_payload=True,
        )
        results = response.points
        return [
            {
                "id": r.id,
                "score": r.score,
                "text": r.payload["text"],
                "parent_id": r.payload["parent_id"],
                "source_path": r.payload["source_path"],
                "source_name": r.payload["source_name"],
                "payload": r.payload,
            }
            for r in results
        ]

    def get_parent(self, parent_id: str) -> Dict[str, Any]:
        """Récupère le texte du parent pour restitution au LLM."""
        results = self.client.scroll(
            collection_name=self.collection,
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="parent_id", match=MatchValue(value=parent_id)),
                    FieldCondition(key="is_parent", match=MatchValue(value=True)),
                ]
            ),
            limit=1,
        )[0]
        if results:
            return {"text": results[0].payload["text"], "payload": results[0].payload}
        return None

    def count(self) -> int:
        return self.client.count(collection_name=self.collection).count

    def reset(self):
        """Supprime et recrée la collection (vide tout l'index)."""
        self.client.delete_collection(collection_name=self.collection)
        self._ensure_collection()

    def get_indexed_file_hashes(self, owner: str = None) -> Dict[str, str]:
        """Empreinte (file_hash) de chaque document déjà indexé.

        Lit uniquement les chunks PARENTS (un par document, bien moins
        nombreux que les children) et ne récupère que les 2 champs utiles —
        c'est la base de l'indexation incrémentale : comparer ce dict à
        l'état du disque pour savoir quoi (ré)indexer.
        """
        conditions = [FieldCondition(key="is_parent", match=MatchValue(value=True))]
        if owner is not None:
            conditions.append(FieldCondition(key="owner", match=MatchValue(value=owner)))
        result: Dict[str, str] = {}
        offset = None
        while True:
            batch, offset = self.client.scroll(
                collection_name=self.collection,
                scroll_filter=Filter(must=conditions),
                limit=500,
                offset=offset,
                with_payload=["source_path", "file_hash"],
                with_vectors=False,
            )
            for r in batch:
                path = r.payload.get("source_path")
                if path:
                    result[path] = r.payload.get("file_hash", "")
            if offset is None:
                break
        return result

    def delete_by_source_path(self, source_path: str, owner: str = None) -> None:
        """Supprime tous les chunks (parents + children) d'un fichier source.

        Utilisé avant de ré-indexer un fichier modifié (évite les doublons/
        chunks orphelins) ou pour purger un fichier disparu du disque.
        """
        conditions = [FieldCondition(key="source_path", match=MatchValue(value=source_path))]
        if owner is not None:
            conditions.append(FieldCondition(key="owner", match=MatchValue(value=owner)))
        self.client.delete(
            collection_name=self.collection,
            points_selector=FilterSelector(filter=Filter(must=conditions)),
        )

    def list_all_children(self) -> List[Dict[str, Any]]:
        """Pour le BM25 index : récupère tous les children."""
        results = []
        offset = None
        while True:
            batch, offset = self.client.scroll(
                collection_name=self.collection,
                scroll_filter=Filter(
                    must=[FieldCondition(key="is_parent", match=MatchValue(value=False))]
                ),
                limit=500,
                offset=offset,
            )
            for r in batch:
                results.append({
                    "id": r.id,
                    "text": r.payload["text"],
                    "parent_id": r.payload["parent_id"],
                    "payload": r.payload,
                })
            if offset is None:
                break
        return results
