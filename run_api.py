"""Lanceur du backend API Migroo + frontend JS.

USAGE :
    python run_api.py                # http://127.0.0.1:8000
    python run_api.py --port 8080

Ce lanceur applique les mêmes garde-fous que run_demo.py :
  - bypass proxy pour localhost (évite les 504),
  - mode HuggingFace offline (démarrage rapide, modèle déjà en cache),
  - chargement de .env (clé GROQ, etc.),
  - import de torch EN PREMIER (ordre DLL Windows, même si uvicorn n'importe pas
    pandas, on reste cohérent et sûr).
"""
import sys
import os
import faulthandler
from pathlib import Path

faulthandler.enable()

# Configuration runtime centralisée : UTF-8 + proxy (localhost direct, proxy
# système Windows propagé pour les appels LLM externes) + HuggingFace offline.
from src.runtime_setup import configure
configure()


def _load_dotenv():
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

# torch en premier (réserve ses DLL natives).
import torch  # noqa: F401, E402
import uvicorn  # noqa: E402


def _arg(flag: str, default):
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


if __name__ == "__main__":
    host = _arg("--host", "127.0.0.1")
    port = int(_arg("--port", "8000"))
    # Import après torch pour garantir l'ordre.
    from src.api.server import app
    print(f"→ Migroo API + frontend : http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")
