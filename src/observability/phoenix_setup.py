"""Initialisation de Phoenix (Arize) pour l'observabilité du pipeline RAG.

ADDITIF & OPTIONNEL : ne modifie jamais le cœur. Si Phoenix n'est pas installé
ou si le serveur n'est pas joignable, le traçage devient un no-op et le pipeline
fonctionne exactement comme avant.

Modèle retenu : SERVEUR SÉPARÉ (comme Qdrant via Docker).
Le serveur embarqué `px.launch_app()` s'est révélé peu fiable ("server took too
long to start"). On exporte donc les traces vers un serveur Phoenix indépendant :

    docker run -d --name migroo-phoenix -p 6006:6006 arizephoenix/phoenix:latest

Puis on ouvre l'UI sur http://localhost:6006. Phoenix tourne 100% en local →
aucune donnée ne quitte le PC (invariant de confidentialité respecté).
"""
from __future__ import annotations
from typing import Optional
import urllib.request

DEFAULT_ENDPOINT = "http://localhost:6006"

_TRACER = None
_SESSION_URL: Optional[str] = None
_ENABLED = False


def _server_reachable(base_url: str, timeout: float = 2.0) -> bool:
    """Vérifie qu'un serveur Phoenix répond sur base_url."""
    try:
        urllib.request.urlopen(base_url, timeout=timeout)
        return True
    except Exception:
        return False


def init_phoenix(
    endpoint: str = DEFAULT_ENDPOINT,
    project_name: str = "migroo-local",
    require_server: bool = True,
):
    """Initialise le tracer OpenTelemetry exportant vers un serveur Phoenix.

    Args:
        endpoint: URL de base du serveur Phoenix (UI + ingestion), ex.
                  "http://localhost:6006".
        project_name: nom du projet sous lequel les traces apparaissent.
        require_server: si True, refuse d'activer le traçage quand le serveur
                        n'est pas joignable (évite des spans perdus en silence).

    Returns:
        Le tracer OTel si l'activation réussit, sinon None (no-op).
    """
    global _TRACER, _SESSION_URL, _ENABLED
    if _TRACER is not None:
        return _TRACER

    try:
        from phoenix.otel import register
    except ImportError:
        print(
            "⚠️  Observabilité désactivée : Phoenix non installé.\n"
            "    Pour l'activer : pip install -r requirements-observability.txt"
        )
        return None

    base = endpoint.rstrip("/")

    if require_server and not _server_reachable(base):
        print(
            f"⚠️  Serveur Phoenix injoignable sur {base}.\n"
            f"    Démarre-le :  docker run -d --name migroo-phoenix -p 6006:6006 "
            f"arizephoenix/phoenix:latest\n"
            f"    Puis réessaie. (Traçage désactivé pour cette session.)"
        )
        return None

    collector_endpoint = base + "/v1/traces"
    try:
        register(
            project_name=project_name,
            endpoint=collector_endpoint,
            protocol="http/protobuf",     # HTTP (évite le gRPC :4317)
            auto_instrument=False,        # on instrumente notre code custom à la main
            set_global_tracer_provider=True,
            batch=False,                  # flush immédiat : pratique en démo
        )
    except TypeError:
        # Compat anciennes/nouvelles versions de phoenix.otel.register
        register(project_name=project_name, endpoint=collector_endpoint)

    from opentelemetry import trace
    _TRACER = trace.get_tracer("migroo.observability")
    _SESSION_URL = base
    _ENABLED = True
    print(f"✓ Traçage RAG actif (projet '{project_name}') → UI : {base}")
    return _TRACER


def get_tracer():
    """Renvoie le tracer courant (ou None si non initialisé)."""
    return _TRACER


def phoenix_url() -> Optional[str]:
    """URL de l'UI Phoenix, si le traçage est actif."""
    return _SESSION_URL


def is_enabled() -> bool:
    """True si le traçage est actif."""
    return _ENABLED
