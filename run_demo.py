"""Lanceur de la démo Streamlit Migroo Local.

POURQUOI ce fichier ?
---------------------
Sous Windows, `import pandas` puis `import torch` provoque une
`OSError: [WinError 1114]` (échec d'init de c10.dll de PyTorch) : pandas/numpy
chargent des DLL natives qui entrent en conflit avec celles de PyTorch si torch
est importé APRÈS. L'ordre inverse (torch d'abord) fonctionne.

Or `streamlit run app.py` démarre un processus qui importe streamlit (et donc
pandas) AVANT de lire notre script — impossible de corriger l'ordre depuis le
script lui-même. Ce lanceur importe torch en TOUT PREMIER, puis démarre
Streamlit en in-process : l'ordre torch→pandas est ainsi garanti au niveau du
processus.

USAGE :
    python run_demo.py
    python run_demo.py --server.port 8502   # options streamlit passées telles quelles
"""
import sys
import os
import faulthandler

# Dump la pile (Python ET C) en cas de crash natif (segfault) ou de signal.
# Permet de diagnostiquer un arrêt "sans traceback" du serveur Streamlit.
faulthandler.enable()

# 0) Configuration runtime centralisée : UTF-8 + proxy (localhost direct + proxy
#    système Windows propagé) + HuggingFace offline.
from src.runtime_setup import configure
configure()

# 1) Charger PyTorch en PREMIER (réserve correctement ses DLL natives type c10.dll).
import torch  # noqa: F401

# 2) Démarrer Streamlit en in-process (même processus → ordre torch→pandas conservé).
from pathlib import Path
from streamlit.web import cli as stcli

APP = str(Path(__file__).resolve().parent / "src" / "ui" / "streamlit_app.py")

if __name__ == "__main__":
    # Reconstruit argv pour streamlit : `streamlit run <app> [options...]`
    extra_args = sys.argv[1:]
    sys.argv = ["streamlit", "run", APP, *extra_args]
    sys.exit(stcli.main())
