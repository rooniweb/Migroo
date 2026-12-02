"""Détection automatique des dossiers utilisateur standards.

Supporte Windows / Mac / Linux. Propose une liste de dossiers pertinents
à indexer, que l'utilisateur peut confirmer ou modifier.
"""
from pathlib import Path
from dataclasses import dataclass
from typing import List
import os
import platform


@dataclass
class DetectedFolder:
    path: Path
    name: str              # label affiché à l'utilisateur
    recommended: bool      # coché par défaut ?
    reason: str            # pourquoi on le propose (ou pas)


def _home() -> Path:
    return Path.home()


def _exists_and_nonempty(p: Path) -> bool:
    if not p.exists() or not p.is_dir():
        return False
    try:
        next(p.iterdir())
        return True
    except (StopIteration, PermissionError):
        return False


def detect_onedrive() -> List[DetectedFolder]:
    """Détecte les dossiers OneDrive (perso + entreprise).
    Sur Windows, les variables d'env OneDrive / OneDriveCommercial pointent dessus.
    """
    found = []
    # Windows : variables d'environnement natives
    for env_var, label in [
        ("OneDrive", "OneDrive"),
        ("OneDriveConsumer", "OneDrive Personnel"),
        ("OneDriveCommercial", "OneDrive - Entreprise"),
    ]:
        val = os.environ.get(env_var)
        if val:
            p = Path(val)
            if _exists_and_nonempty(p):
                found.append(DetectedFolder(
                    path=p, name=label, recommended=True,
                    reason="Dossier OneDrive synchronisé localement",
                ))
    # Fallback : chercher ~/OneDrive*
    if not found:
        for pattern in ["OneDrive", "OneDrive - *"]:
            for p in _home().glob(pattern):
                if p.is_dir() and _exists_and_nonempty(p):
                    found.append(DetectedFolder(
                        path=p, name=p.name, recommended=True,
                        reason="Dossier OneDrive synchronisé localement",
                    ))
    return found


def detect_standard_folders() -> List[DetectedFolder]:
    """Détecte les dossiers utilisateur standards (Documents, Desktop, etc.)."""
    home = _home()
    system = platform.system()

    # Mapping des dossiers standards. On couvre les 3 OS.
    candidates = []

    if system == "Windows":
        candidates = [
            ("Documents", "Documents", True, "Documents principaux"),
            ("Desktop", "Bureau", True, "Fichiers du Bureau"),
            ("Downloads", "Téléchargements", True,
             "Téléchargements (filtre intelligent appliqué : >6 mois exclus)"),
        ]
    elif system == "Darwin":  # Mac
        candidates = [
            ("Documents", "Documents", True, "Documents principaux"),
            ("Desktop", "Bureau", True, "Fichiers du Bureau"),
            ("Downloads", "Téléchargements", True,
             "Téléchargements (filtre intelligent appliqué : >6 mois exclus)"),
        ]
    else:  # Linux
        candidates = [
            ("Documents", "Documents", True, "Documents principaux"),
            ("Desktop", "Bureau", True, "Fichiers du Bureau"),
            ("Downloads", "Téléchargements", True,
             "Téléchargements (filtre intelligent appliqué : >6 mois exclus)"),
        ]

    detected = []
    for subdir, label, recommended, reason in candidates:
        p = home / subdir
        if _exists_and_nonempty(p):
            detected.append(DetectedFolder(
                path=p, name=label, recommended=recommended, reason=reason,
            ))

    # OneDrive en plus
    detected.extend(detect_onedrive())

    return detected


def run_wizard(detected: List[DetectedFolder]) -> List[DetectedFolder]:
    """Wizard CLI : affiche la liste détectée, demande confirmation à l'utilisateur.
    Version UI graphique arrivera en V2 avec customtkinter.
    """
    from rich.console import Console
    from rich.panel import Panel
    from rich.prompt import Confirm

    console = Console()

    console.print(Panel.fit(
        "[bold cyan]Migroo Local — Configuration initiale[/]\n"
        "J'ai détecté les dossiers suivants sur ta machine.\n"
        "Confirme ceux que tu veux indexer.",
        border_style="cyan",
    ))

    selected = []
    for folder in detected:
        default = folder.recommended
        prefix = "[green]✓[/]" if default else "[dim]○[/]"
        console.print(
            f"\n{prefix} [bold]{folder.name}[/]\n"
            f"   [dim]{folder.path}[/]\n"
            f"   [dim italic]{folder.reason}[/]"
        )
        if Confirm.ask(f"   Indexer ce dossier ?", default=default):
            selected.append(folder)

    # Permettre l'ajout d'un dossier custom
    while Confirm.ask("\nAjouter un autre dossier à indexer ?", default=False):
        path_str = console.input("   Chemin du dossier : ")
        p = Path(path_str).expanduser().resolve()
        if not p.is_dir():
            console.print(f"   [red]✗ Dossier introuvable : {p}[/]")
            continue
        name = console.input(f"   Nom de ce dossier (défaut: {p.name}) : ") or p.name
        selected.append(DetectedFolder(
            path=p, name=name, recommended=True, reason="Ajouté manuellement",
        ))
        console.print(f"   [green]✓ Ajouté : {p}[/]")

    return selected


def write_config(selected: List[DetectedFolder], config_path: str = "config.yaml"):
    """Génère le config.yaml à partir de la sélection utilisateur."""
    import yaml

    # Charge le template depuis config.example.yaml s'il existe
    example_path = Path("config.example.yaml")
    if example_path.exists():
        with open(example_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
    else:
        cfg = _default_config()

    # Remplace les sources par celles sélectionnées
    cfg["sources"] = [
        {"path": str(f.path), "name": f.name}
        for f in selected
    ]

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)

    from rich.console import Console
    Console().print(f"\n[bold green]✓ Config écrit dans {config_path}[/]")


def _default_config() -> dict:
    """Config de secours si config.example.yaml n'est pas trouvé."""
    return {
        "sources": [],
        "extensions": [".pdf", ".docx", ".md", ".txt"],
        "exclusions": _default_exclusions(),
        "embedder": {
            "model": "BAAI/bge-m3",
            "dimensions": 1024,
            "device": "cpu",
        },
        "vector_store": {
            "type": "qdrant",
            "path": "./data/qdrant",
            "collection": "migroo_local",
        },
        "llm": {
            "provider": "ollama",
            "model": "qwen2.5:14b",
            "base_url": "http://localhost:11434",
            "temperature": 0.1,
        },
        "retrieval": {
            "top_k_dense": 20,
            "top_k_bm25": 20,
            "top_k_final": 5,
            "hybrid_alpha": 0.5,
        },
        "chunking": {
            "chunk_size": 512,
            "chunk_overlap": 50,
            "hierarchical": True,
        },
        "service": {
            "host": "127.0.0.1",
            "port": 7842,
            "hotkey": "ctrl+shift+space",
            "enable_tray": True,
            "enable_hotkey": True,
            "autostart": False,
        },
    }


def _default_exclusions() -> dict:
    return {
        "patterns": [
            "~$*",           # fichiers Office ouverts
            "*.tmp", "*.temp", "*.cache", "*.log", "*.bak",
            ".DS_Store", "Thumbs.db", "desktop.ini",
        ],
        "directories": [
            "node_modules", ".git", ".venv", "venv", "__pycache__",
            ".idea", ".vscode", "$RECYCLE.BIN", ".Trash", "System Volume Information",
            ".cache", ".npm", ".yarn",
        ],
        "max_file_size_mb": 50,
        "downloads_filters": {
            "max_age_days": 180,       # exclut >6 mois dans Téléchargements
            "min_pdf_size_kb": 100,    # exclut les petits PDFs (tickets/reçus)
        },
    }
