"""Filtres d'exclusion pour l'indexation.

Applique :
- Patterns de fichiers (~$*, *.tmp...)
- Dossiers exclus (node_modules, .git...)
- Taille max
- Filtres spéciaux Téléchargements (âge, taille minimale des PDFs)
"""
from pathlib import Path
from fnmatch import fnmatch
from datetime import datetime, timedelta
from typing import Dict, List, Optional


class ExclusionFilter:
    def __init__(self, exclusions: Dict):
        self.file_patterns: List[str] = exclusions.get("patterns", [])
        self.excluded_dirs: set = set(exclusions.get("directories", []))
        self.max_size_bytes: int = exclusions.get("max_file_size_mb", 50) * 1024 * 1024

        dl = exclusions.get("downloads_filters", {})
        self.dl_max_age_days: Optional[int] = dl.get("max_age_days")
        self.dl_min_pdf_kb: Optional[int] = dl.get("min_pdf_size_kb")

    def should_skip_dir(self, path: Path) -> bool:
        """Retourne True si le dossier entier doit être ignoré."""
        return path.name in self.excluded_dirs

    def should_skip_file(self, path: Path, is_downloads_source: bool = False) -> Optional[str]:
        """Retourne None si le fichier est OK, sinon une raison de skip (pour logging)."""
        # Patterns
        for pattern in self.file_patterns:
            if fnmatch(path.name, pattern):
                return f"pattern:{pattern}"

        # Taille
        try:
            size = path.stat().st_size
        except (OSError, PermissionError):
            return "unreadable"

        if size > self.max_size_bytes:
            return f"too_large:{size // (1024*1024)}MB"

        if size == 0:
            return "empty_file"

        # Filtres spécifiques Téléchargements
        if is_downloads_source:
            reason = self._check_downloads_filter(path, size)
            if reason:
                return reason

        return None

    def _check_downloads_filter(self, path: Path, size: int) -> Optional[str]:
        # Âge
        if self.dl_max_age_days is not None:
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime)
                age = datetime.now() - mtime
                if age > timedelta(days=self.dl_max_age_days):
                    return f"downloads_too_old:{age.days}d"
            except (OSError, PermissionError):
                pass

        # PDF trop petits (probablement des tickets/reçus)
        if (
            self.dl_min_pdf_kb is not None
            and path.suffix.lower() == ".pdf"
            and size < self.dl_min_pdf_kb * 1024
        ):
            return f"downloads_small_pdf:{size // 1024}KB"

        return None


def walk_with_exclusions(
    root: Path,
    filter_: ExclusionFilter,
    extensions: List[str],
    is_downloads_source: bool = False,
):
    """Générateur qui parcourt un dossier en appliquant les exclusions.
    Yield (file_path, skip_reason_or_None) pour tous les fichiers rencontrés.
    """
    extensions_set = {e.lower() for e in extensions}

    for current_dir, dirnames, filenames in _walk_safe(root):
        # Filtre les sous-dossiers IN-PLACE pour que os.walk ne les visite pas
        dirnames[:] = [d for d in dirnames if not filter_.should_skip_dir(Path(d))]

        for fname in filenames:
            fpath = Path(current_dir) / fname
            if fpath.suffix.lower() not in extensions_set:
                continue
            reason = filter_.should_skip_file(fpath, is_downloads_source)
            yield fpath, reason


def _walk_safe(root: Path):
    """os.walk avec gestion des PermissionError."""
    import os
    try:
        yield from os.walk(str(root), onerror=lambda e: None)
    except Exception:
        return
