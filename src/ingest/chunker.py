"""Chunking hiérarchique parent-child.

On coupe le document en "parents" (gros blocs ~2000 tokens) et chaque parent
contient des "children" (~500 tokens). On indexe les children (précision)
mais on restitue le parent au LLM (contexte).
"""
from dataclasses import dataclass
from typing import List, Tuple
import uuid
import hashlib

from .parsers import ParsedDoc, format_locator


@dataclass
class Chunk:
    chunk_id: str
    text: str
    parent_id: str        # même id si c'est un parent
    source_path: str
    source_name: str
    metadata: dict
    is_parent: bool


def _hash_id(text: str) -> str:
    """ID déterministe basé sur le contenu (utile pour déduplication)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _split_text(text: str, chunk_size: int, overlap: int) -> List[Tuple[str, int, int]]:
    """Split par caractères avec overlap. Retourne (texte, début, fin) pour
    conserver la position de chaque morceau dans le document d'origine.
    V2 : utiliser llama-index SentenceSplitter pour respecter les phrases."""
    if len(text) <= chunk_size:
        return [(text, 0, len(text))]
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append((text[start:end], start, end))
        if end == len(text):
            break
        start = end - overlap
    return chunks


def chunk_document(
    doc: ParsedDoc,
    chunk_size: int = 512,
    chunk_overlap: int = 50,
    parent_multiplier: int = 4,
) -> List[Chunk]:
    """Retourne la liste des chunks (parents + children) pour un document."""
    parent_size = chunk_size * parent_multiplier
    parent_texts = _split_text(doc.text, parent_size, chunk_overlap * 2)

    all_chunks: List[Chunk] = []
    base_metadata = {
        **doc.metadata,
        "source_path": str(doc.source_path),
        "source_name": doc.source_name,
    }

    locators = getattr(doc, "locators", []) or []

    def _meta(start: int, end: int) -> dict:
        """Métadonnées enrichies du repère de localisation dans le document."""
        return {
            **base_metadata,
            "char_start": start,
            "char_end": end,
            "locator": format_locator(locators, start, end),
        }

    for parent_text, p_start, p_end in parent_texts:
        parent_id = _hash_id(parent_text)
        parent = Chunk(
            chunk_id=parent_id,
            text=parent_text,
            parent_id=parent_id,
            source_path=str(doc.source_path),
            source_name=doc.source_name,
            metadata=_meta(p_start, p_end),
            is_parent=True,
        )
        all_chunks.append(parent)

        for child_text, c_start, c_end in _split_text(parent_text, chunk_size, chunk_overlap):
            # Décalage : positions relatives au parent → absolues dans le document
            abs_start, abs_end = p_start + c_start, p_start + c_end
            child_id = _hash_id(f"{parent_id}::{child_text}")
            all_chunks.append(Chunk(
                chunk_id=child_id,
                text=child_text,
                parent_id=parent_id,
                source_path=str(doc.source_path),
                source_name=doc.source_name,
                metadata=_meta(abs_start, abs_end),
                is_parent=False,
            ))

    return all_chunks
