"""Embedder local basé sur sentence-transformers.

Modèle par défaut : BAAI/bge-m3 (multilingue FR/EN, 1024 dims).
Tourne en CPU par défaut (acceptable pour <10k docs).
"""
from typing import List, Optional
import numpy as np


class Embedder:
    def __init__(
        self,
        model_name: str = "BAAI/bge-m3",
        device: str = "cpu",
    ):
        # Import lazy pour éviter de charger torch au démarrage du CLI
        from sentence_transformers import SentenceTransformer
        self.model_name = model_name
        self.device = device
        print(f"Chargement de l'embedder {model_name} ({device})...")
        self.model = SentenceTransformer(model_name, device=device)
        self.dim = self.model.get_sentence_embedding_dimension()
        print(f"✓ Embedder prêt ({self.dim} dimensions)")

    def embed(self, texts: List[str], batch_size: int = 32) -> np.ndarray:
        """Retourne une matrice (n_texts, dim) normalisée L2."""
        return self.model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=len(texts) > 100,
        )

    def embed_one(self, text: str) -> np.ndarray:
        """Embedding d'une seule requête."""
        return self.embed([text])[0]


# Singleton pour éviter de recharger le modèle
_embedder: Optional[Embedder] = None


def get_embedder(model_name: str = "BAAI/bge-m3", device: str = "cpu") -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder(model_name, device)
    return _embedder
