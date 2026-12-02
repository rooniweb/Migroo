"""Retrieval hybride : BM25 + dense, fusion par RRF (Reciprocal Rank Fusion).

RRF est plus robuste que la fusion pondérée linéaire car indifférent
aux échelles des scores des deux méthodes.
"""
from typing import List, Dict, Any
from rank_bm25 import BM25Okapi
import re

from ..index.store import VectorStore
from ..index.embedder import Embedder


def _tokenize(text: str) -> List[str]:
    """Tokenization simple adaptée au français. V2 : utiliser spaCy fr_core_news."""
    return re.findall(r"\b\w+\b", text.lower())


class HybridRetriever:
    def __init__(self, store: VectorStore, embedder: Embedder):
        self.store = store
        self.embedder = embedder
        self._bm25 = None
        self._bm25_corpus = None  # liste de dicts {id, text, parent_id, ...}

    def build_bm25(self):
        """Construit l'index BM25 en mémoire depuis tous les children du store."""
        print("Construction de l'index BM25...")
        self._bm25_corpus = self.store.list_all_children()
        if not self._bm25_corpus:
            print("⚠️  Aucun chunk dans le store — BM25 vide")
            return
        tokenized = [_tokenize(c["text"]) for c in self._bm25_corpus]
        self._bm25 = BM25Okapi(tokenized)
        print(f"✓ BM25 indexé sur {len(self._bm25_corpus)} chunks")

    def _search_bm25(self, query: str, top_k: int, owner: str = None) -> List[Dict[str, Any]]:
        if self._bm25 is None:
            return []
        scores = self._bm25.get_scores(_tokenize(query))
        # Tri global puis filtre owner : global + documents de l'utilisateur.
        ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
        results = []
        for i in ranked:
            if scores[i] <= 0:
                break
            if owner is not None:
                doc_owner = self._bm25_corpus[i].get("payload", {}).get("owner", "global")
                if doc_owner not in ("global", owner):
                    continue
            results.append({**self._bm25_corpus[i], "score": float(scores[i])})
            if len(results) >= top_k:
                break
        return results

    def _search_dense(self, query: str, top_k: int, owner: str = None) -> List[Dict[str, Any]]:
        query_vec = self.embedder.embed_one(query)
        return self.store.search(query_vec, top_k=top_k, only_children=True, owner=owner)

    @staticmethod
    def _rrf_fusion(lists: List[List[Dict]], k: int = 60) -> List[Dict]:
        """Reciprocal Rank Fusion. Chaque doc reçoit sum(1/(k+rank)) sur chaque liste."""
        scores: Dict = {}
        for lst in lists:
            for rank, item in enumerate(lst):
                doc_id = item["id"]
                if doc_id not in scores:
                    scores[doc_id] = {"item": item, "score": 0.0}
                scores[doc_id]["score"] += 1.0 / (k + rank + 1)
        fused = sorted(scores.values(), key=lambda x: -x["score"])
        return [{**d["item"], "fused_score": d["score"]} for d in fused]

    def retrieve(
        self,
        query: str,
        top_k_dense: int = 20,
        top_k_bm25: int = 20,
        top_k_final: int = 5,
        owner: str = None,
    ) -> List[Dict[str, Any]]:
        """Retourne les top_k_final chunks children (avec leur parent fetché).
        Chaque résultat contient :
          - text : texte du CHILD (pour scoring/affichage)
          - parent_text : texte du PARENT (à passer au LLM)
          - source_path, source_name

        `owner` : restreint aux chunks "global" + ceux de cet utilisateur.
        """
        dense_results = self._search_dense(query, top_k_dense, owner=owner)
        bm25_results = self._search_bm25(query, top_k_bm25, owner=owner)

        fused = self._rrf_fusion([dense_results, bm25_results])
        top = fused[:top_k_final]

        # Récupérer les parents pour restituer le contexte au LLM
        enriched = []
        seen_parents = set()
        for item in top:
            parent_id = item["parent_id"]
            if parent_id in seen_parents:
                continue  # dédup par parent : évite de passer 2x le même contexte
            seen_parents.add(parent_id)
            parent = self.store.get_parent(parent_id)
            enriched.append({
                "text": item["text"],
                "parent_text": parent["text"] if parent else item["text"],
                "source_path": item["payload"]["source_path"],
                "source_name": item["payload"]["source_name"],
                # Repère de localisation dans le document (p. 3, § 12-15, l. 40-52)
                "locator": item["payload"].get("locator", ""),
                "score": item["fused_score"],
            })
        return enriched
