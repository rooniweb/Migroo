"""Configuration runtime partagée par tous les points d'entrée (CLI, API, UI).

À appeler EN TOUT PREMIER, avant d'importer torch / sentence-transformers /
le client LLM. N'utilise que la stdlib (aucune dépendance lourde) → import rapide
et sans effet de bord.

Régle, dans l'ordre :
  1. Console en UTF-8 (Windows cp1252 plante sur ✓ → …).
  2. Proxy : localhost en direct (NO_PROXY) ; proxy système Windows propagé dans
     HTTP(S)_PROXY si absent → les appels LLM externes (Groq) passent par le proxy
     d'entreprise même quand le process n'hérite pas des variables du shell
     (service, tâche planifiée, IDE, preview).
  3. HuggingFace offline (modèle d'embedding déjà en cache).
"""
from __future__ import annotations
import os
import sys


def _setup_console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def _read_windows_system_proxy() -> str | None:
    """Lit le proxy système Windows (HKCU Internet Settings). Renvoie 'http://host:port' ou None."""
    try:
        import winreg
    except ImportError:
        return None
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        try:
            enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enable:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        finally:
            key.Close()
    except (OSError, FileNotFoundError):
        return None
    if not server:
        return None
    # Format "host:port" (proxy unique) ou "http=...;https=..." (par protocole)
    if "=" in server:
        # Récupérer l'entrée https= ou http=
        parts = dict(
            p.split("=", 1) for p in server.split(";") if "=" in p
        )
        server = parts.get("https") or parts.get("http")
        if not server:
            return None
    return server if server.startswith("http") else f"http://{server}"


def _setup_proxy() -> None:
    # 1) localhost toujours en direct (Qdrant :6333, Phoenix :6006)
    for var in ("NO_PROXY", "no_proxy"):
        items = [h.strip() for h in os.environ.get(var, "").split(",") if h.strip()]
        for h in ("localhost", "127.0.0.1", "::1"):
            if h not in items:
                items.append(h)
        os.environ[var] = ",".join(items)

    # 2) Proxy externe : si absent de l'env, le récupérer du proxy système Windows
    has_proxy = any(
        os.environ.get(v) for v in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
    )
    if not has_proxy:
        proxy = _read_windows_system_proxy()
        if proxy:
            for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                os.environ.setdefault(var, proxy)
            print(f"✓ Proxy système détecté et appliqué : {proxy}")


def _setup_hf_offline() -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def configure() -> None:
    """Point d'entrée unique : à appeler en première ligne des lanceurs."""
    _setup_console_utf8()
    _setup_proxy()
    _setup_hf_offline()
