"""Wrappers traçants autour du pipeline existant — ADDITIF.

Ces fonctions ENVELOPPENT les appels publics du cœur (`retriever.retrieve()`,
`generate_stream()`) pour émettre des spans OpenTelemetry au format OpenInference
(compris nativement par Phoenix). Elles NE MODIFIENT PAS le cœur.

Direction des dépendances : entrée (UI/CLI) → observability → (lit) cœur.
Le cœur n'importe jamais ce module.

Si Phoenix n'est pas initialisé (`get_tracer() is None`), chaque wrapper se
comporte comme un passthrough strict du pipeline d'origine.
"""
from __future__ import annotations
import json
from typing import List, Dict, Iterator, Optional, Any
from contextlib import contextmanager

from .phoenix_setup import get_tracer

# --- Clés OpenInference (contrat stable de la convention sémantique) ---
# Définies en dur pour éviter une dépendance fragile à openinference.semconv.
SPAN_KIND = "openinference.span.kind"
INPUT_VALUE = "input.value"
OUTPUT_VALUE = "output.value"
RETRIEVAL_DOCS = "retrieval.documents"
DOC_CONTENT = "document.content"
DOC_ID = "document.id"
DOC_SCORE = "document.score"
DOC_METADATA = "document.metadata"
LLM_MODEL = "llm.model_name"
LLM_IN_MSGS = "llm.input_messages"
LLM_OUT_MSGS = "llm.output_messages"
MSG_ROLE = "message.role"
MSG_CONTENT = "message.content"
TOK_PROMPT = "llm.token_count.prompt"
TOK_COMPLETION = "llm.token_count.completion"


def _approx_tokens(text: str) -> int:
    """Estimation ~4 chars/token, sans dépendance tiktoken."""
    return max(1, len(text) // 4)


@contextmanager
def traced_query_span(question: str):
    """Span racine (CHAIN) englobant retrieval + génération d'une requête.

    Usage :
        with traced_query_span(question):
            chunks = traced_retrieve(...)
            for tok in traced_generate_stream(...): ...
    """
    tracer = get_tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span("migroo.query") as span:
        span.set_attribute(SPAN_KIND, "CHAIN")
        span.set_attribute(INPUT_VALUE, question)
        yield span


def traced_retrieve(
    retriever,
    question: str,
    *,
    top_k_dense: int,
    top_k_bm25: int,
    top_k_final: int,
) -> List[Dict[str, Any]]:
    """Enveloppe `retriever.retrieve()` dans un span RETRIEVER."""
    tracer = get_tracer()
    if tracer is None:
        return retriever.retrieve(
            question,
            top_k_dense=top_k_dense,
            top_k_bm25=top_k_bm25,
            top_k_final=top_k_final,
        )
    with tracer.start_as_current_span("retrieve.hybrid") as span:
        span.set_attribute(SPAN_KIND, "RETRIEVER")
        span.set_attribute(INPUT_VALUE, question)
        chunks = retriever.retrieve(
            question,
            top_k_dense=top_k_dense,
            top_k_bm25=top_k_bm25,
            top_k_final=top_k_final,
        )
        for i, c in enumerate(chunks):
            prefix = f"{RETRIEVAL_DOCS}.{i}."
            span.set_attribute(prefix + DOC_CONTENT, c.get("parent_text") or c.get("text", ""))
            span.set_attribute(prefix + DOC_ID, str(c.get("source_path", "")))
            try:
                span.set_attribute(prefix + DOC_SCORE, float(c.get("score", 0.0)))
            except (TypeError, ValueError):
                pass
            span.set_attribute(
                prefix + DOC_METADATA,
                json.dumps(
                    {
                        "source_name": c.get("source_name"),
                        "source_path": c.get("source_path"),
                    },
                    ensure_ascii=False,
                ),
            )
        span.set_attribute("retrieval.documents.count", len(chunks))
        return chunks


def traced_generate_stream(
    question: str,
    chunks: List[Dict],
    llm_cfg: Dict,
    history: Optional[List[Dict]] = None,
) -> Iterator[str]:
    """Enveloppe `generate_stream()` dans un span LLM. Yield les tokens à l'identique.

    Le span capture : modèle, messages d'entrée (system + user), réponse complète,
    estimations de tokens in/out.
    """
    # Import local : observability LIT le cœur, le cœur n'importe jamais observability.
    from ..generate.llm import generate_stream, _build_user_prompt, SYSTEM_PROMPT

    tracer = get_tracer()
    if tracer is None:
        yield from generate_stream(question, chunks, llm_cfg, history)
        return

    user_prompt = _build_user_prompt(question, chunks)
    with tracer.start_as_current_span("llm.generate") as span:
        span.set_attribute(SPAN_KIND, "LLM")
        span.set_attribute(LLM_MODEL, str(llm_cfg.get("model", "?")))
        span.set_attribute(INPUT_VALUE, user_prompt)
        span.set_attribute(f"{LLM_IN_MSGS}.0.{MSG_ROLE}", "system")
        span.set_attribute(f"{LLM_IN_MSGS}.0.{MSG_CONTENT}", SYSTEM_PROMPT)
        span.set_attribute(f"{LLM_IN_MSGS}.1.{MSG_ROLE}", "user")
        span.set_attribute(f"{LLM_IN_MSGS}.1.{MSG_CONTENT}", user_prompt)
        span.set_attribute(TOK_PROMPT, _approx_tokens(SYSTEM_PROMPT + user_prompt))

        collected: List[str] = []
        try:
            for token in generate_stream(question, chunks, llm_cfg, history):
                collected.append(token)
                yield token
        finally:
            full = "".join(collected)
            span.set_attribute(OUTPUT_VALUE, full)
            span.set_attribute(f"{LLM_OUT_MSGS}.0.{MSG_ROLE}", "assistant")
            span.set_attribute(f"{LLM_OUT_MSGS}.0.{MSG_CONTENT}", full)
            span.set_attribute(TOK_COMPLETION, _approx_tokens(full))
