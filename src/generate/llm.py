"""Génération LLM multi-providers : Ollama, OpenAI, Claude, Gemini, Groq.

Le provider est sélectionné via `cfg.llm.provider`. Les clés API sont lues
depuis les variables d'environnement (ou directement depuis le config si
l'utilisateur préfère, mais ce n'est pas recommandé).

Variables d'env attendues selon le provider :
  - openai   : OPENAI_API_KEY
  - anthropic: ANTHROPIC_API_KEY
  - gemini   : GEMINI_API_KEY  (ou GOOGLE_API_KEY)
  - groq     : GROQ_API_KEY
  - ollama   : aucune (local)
"""
from typing import List, Dict, Iterator, Optional
import os


SYSTEM_PROMPT = """Tu es Migroo, l'assistant de mémoire individuelle d'un employé de Sonatel.
Tu réponds aux questions de l'utilisateur en te basant UNIQUEMENT sur les extraits de documents personnels qui te sont fournis.

Règles strictes :
1. Si la réponse n'est pas dans les extraits fournis, réponds honnêtement : "Je ne trouve pas cette information dans tes documents."
2. Cite systématiquement tes sources avec [1], [2], etc. à la fin de chaque affirmation factuelle.
3. Réponse courte et factuelle par défaut. Si l'utilisateur veut plus de détails, il peut redemander.
4. Utilise le français et le vocabulaire métier de Sonatel (programmes de transformation du SI, offres télécom, etc.)
5. N'invente JAMAIS de noms de fichiers, de personnes ou de données. Uniquement ce qui est dans les extraits.
6. Quand l'utilisateur demande où se trouve une information (répertoire, dossier, chemin), donne le chemin complet exact tel qu'il apparaît dans le champ "Chemin complet" ou "Répertoire" de chaque extrait.
7. Quand un extrait porte un champ "Emplacement" (ex. « p. 3 », « § 12-15 », « l. 40-52 »), mentionne-le pour que l'utilisateur retrouve le passage précis dans le document.

Format de sortie :
- Markdown simple uniquement : **gras**, listes à puces (-), titres (##), `code`, et tableaux si vraiment pertinent.
- Pour citer une source, utilise EXCLUSIVEMENT [1], [2], [3]. N'utilise JAMAIS d'autres formats de citation (pas de 【…】, pas de †, pas de L1-L4, pas de ‹›).
- Pas de balises HTML, pas de blocs de code sauf pour du vrai code ou un chemin de fichier."""


def _build_context(chunks: List[Dict]) -> str:
    from pathlib import Path
    blocks = []
    for i, chunk in enumerate(chunks, 1):
        full_path = chunk["source_path"]
        p = Path(full_path)
        filename = p.name
        directory = str(p.parent)
        locator = chunk.get("locator") or ""
        blocks.append(
            f"[{i}] Fichier : {filename}\n"
            f"    Répertoire : {directory}\n"
            f"    Source logique : {chunk['source_name']}\n"
            f"    Chemin complet : {full_path}\n"
            + (f"    Emplacement : {locator}\n" if locator else "")
            + f"\n{chunk['parent_text']}\n"
        )
    return "\n---\n".join(blocks)


def _build_user_prompt(question: str, chunks: List[Dict]) -> str:
    if not chunks:
        return f"Question : {question}\n\n(Aucun extrait de document pertinent trouvé dans ta mémoire.)"
    context = _build_context(chunks)
    return f"""Extraits de tes documents personnels :

{context}

---

Question de l'utilisateur : {question}

Réponds en te basant uniquement sur les extraits ci-dessus. Cite tes sources."""


def _resolve_api_key(llm_cfg: Dict, env_var: str) -> Optional[str]:
    """Récupère la clé API depuis le config (api_key) ou depuis l'env."""
    key = llm_cfg.get("api_key")
    if key and key.startswith("${") and key.endswith("}"):
        # Format ${ENV_VAR}
        return os.getenv(key[2:-1])
    return key or os.getenv(env_var)


def _build_messages(question: str, chunks: List[Dict], history: Optional[List[Dict]]) -> List[Dict]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": _build_user_prompt(question, chunks)})
    return messages


# --- Providers ---

def _stream_ollama(messages, llm_cfg) -> Iterator[str]:
    import ollama
    client = ollama.Client(host=llm_cfg.get("base_url", "http://localhost:11434"))
    stream = client.chat(
        model=llm_cfg["model"],
        messages=messages,
        options={"temperature": llm_cfg.get("temperature", 0.1)},
        stream=True,
    )
    for chunk in stream:
        if chunk.get("message", {}).get("content"):
            yield chunk["message"]["content"]


def _stream_openai_compatible(messages, llm_cfg, default_base_url: Optional[str], env_var: str) -> Iterator[str]:
    """Compatible avec OpenAI, Groq, et tout endpoint OpenAI-like (LM Studio, vLLM, etc.)."""
    import time
    import logging
    from openai import OpenAI
    import openai as _openai

    api_key = _resolve_api_key(llm_cfg, env_var)
    if not api_key:
        raise RuntimeError(f"Clé API manquante. Définis ${env_var} ou llm.api_key dans config.yaml.")

    timeout = llm_cfg.get("timeout", 60)
    max_retries = int(llm_cfg.get("retries", 2))
    backoff = float(llm_cfg.get("backoff", 2.0))

    client = OpenAI(
        api_key=api_key,
        base_url=llm_cfg.get("base_url") or default_base_url,
        timeout=timeout,
    )

    # Paramètres de la requête. `temperature: null` dans config.yaml → non envoyé.
    # Les modèles de raisonnement OpenAI (famille gpt-5, o1/o3…) n'acceptent que
    # la valeur par défaut : on retire alors le paramètre automatiquement.
    params = {
        "model": llm_cfg["model"],
        "messages": messages,
        "stream": True,
    }
    temperature = llm_cfg.get("temperature", 0.1)
    if temperature is not None:
        params["temperature"] = temperature

    attempt = 0
    APITimeoutEx = getattr(_openai, "APITimeoutError", None)
    while True:
        try:
            stream = client.chat.completions.create(**params)
            for chunk in stream:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    yield delta
            break
        except Exception as e:
            log = logging.getLogger(__name__)

            # Le modèle refuse la température demandée → on réessaie sans.
            if "temperature" in params and _is_unsupported_temperature(e):
                log.warning(
                    "Le modèle %s n'accepte pas temperature=%s ; nouvel essai "
                    "avec la valeur par défaut du modèle.",
                    params["model"], params.pop("temperature"),
                )
                continue

            is_timeout = APITimeoutEx is not None and isinstance(e, APITimeoutEx)
            attempt += 1
            if is_timeout and attempt <= max_retries:
                wait = backoff * (2 ** (attempt - 1))
                log.warning(
                    "API timeout (attempt %d/%d). Retrying after %.1fs...",
                    attempt, max_retries, wait,
                )
                time.sleep(wait)
                continue
            # re-raise with context for easier debugging
            log.exception("LLM stream failed: %s", e)
            raise


def _is_unsupported_temperature(exc: Exception) -> bool:
    """Détecte le 400 « temperature does not support X with this model »."""
    if getattr(exc, "status_code", None) != 400:
        return False
    msg = str(exc).lower()
    return "temperature" in msg and ("unsupported" in msg or "does not support" in msg)


def _stream_anthropic(messages, llm_cfg) -> Iterator[str]:
    import anthropic
    api_key = _resolve_api_key(llm_cfg, "ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Clé API manquante. Définis $ANTHROPIC_API_KEY ou llm.api_key.")
    client = anthropic.Anthropic(api_key=api_key)

    # Anthropic veut le system à part, et les messages user/assistant uniquement
    system_msg = ""
    user_messages = []
    for m in messages:
        if m["role"] == "system":
            system_msg = m["content"]
        else:
            user_messages.append({"role": m["role"], "content": m["content"]})

    with client.messages.stream(
        model=llm_cfg["model"],
        system=system_msg,
        messages=user_messages,
        temperature=llm_cfg.get("temperature", 0.1),
        max_tokens=llm_cfg.get("max_tokens", 2048),
    ) as stream:
        for text in stream.text_stream:
            yield text


def _stream_gemini(messages, llm_cfg) -> Iterator[str]:
    import google.generativeai as genai
    api_key = _resolve_api_key(llm_cfg, "GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Clé API manquante. Définis $GEMINI_API_KEY ou llm.api_key.")
    genai.configure(api_key=api_key)

    # Gemini : on concatène le system dans le premier user message
    system_msg = ""
    contents = []
    for m in messages:
        if m["role"] == "system":
            system_msg = m["content"]
        else:
            role = "user" if m["role"] == "user" else "model"
            contents.append({"role": role, "parts": [m["content"]]})

    if system_msg and contents and contents[0]["role"] == "user":
        contents[0]["parts"][0] = system_msg + "\n\n" + contents[0]["parts"][0]

    model = genai.GenerativeModel(llm_cfg["model"])
    stream = model.generate_content(
        contents,
        generation_config={"temperature": llm_cfg.get("temperature", 0.1)},
        stream=True,
    )
    for chunk in stream:
        if chunk.text:
            yield chunk.text


# --- Dispatch ---

_PROVIDERS = {
    "ollama": lambda msgs, cfg: _stream_ollama(msgs, cfg),
    "openai": lambda msgs, cfg: _stream_openai_compatible(msgs, cfg, None, "OPENAI_API_KEY"),
    "groq": lambda msgs, cfg: _stream_openai_compatible(msgs, cfg, "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "anthropic": lambda msgs, cfg: _stream_anthropic(msgs, cfg),
    "claude": lambda msgs, cfg: _stream_anthropic(msgs, cfg),
    "gemini": lambda msgs, cfg: _stream_gemini(msgs, cfg),
    "google": lambda msgs, cfg: _stream_gemini(msgs, cfg),
}


def generate_stream(
    question: str,
    chunks: List[Dict],
    llm_cfg: Dict,
    history: Optional[List[Dict]] = None,
) -> Iterator[str]:
    """Génération streamée. Le provider est lu depuis llm_cfg['provider']."""
    provider = (llm_cfg.get("provider") or "ollama").lower()
    if provider not in _PROVIDERS:
        raise ValueError(
            f"Provider LLM inconnu : '{provider}'. "
            f"Disponibles : {', '.join(sorted(_PROVIDERS.keys()))}"
        )
    messages = _build_messages(question, chunks, history)
    yield from _PROVIDERS[provider](messages, llm_cfg)


def generate(
    question: str,
    chunks: List[Dict],
    llm_cfg: Dict,
    history: Optional[List[Dict]] = None,
) -> str:
    """Génération bloquante : agrège le stream."""
    return "".join(generate_stream(question, chunks, llm_cfg, history))
