"""File parsers. Un parser par type, dispatch automatique.

Chaque parser retourne le texte ET une carte de localisation : la liste des
segments (page, paragraphe ou ligne) avec leurs bornes en caractères. Cette
carte permet ensuite au chunker d'indiquer OÙ se trouve chaque extrait dans le
document d'origine (« p. 3 », « § 12-15 », « l. 40-52 »).
"""
from pathlib import Path
from typing import Optional, List, Tuple
from dataclasses import dataclass, field
import hashlib

# (char_start, char_end, kind, number) — kind ∈ {"page", "para", "line"}
LocatorSpan = Tuple[int, int, str, int]

_KIND_LABEL = {"page": "p.", "para": "§", "line": "l."}

# Séparateur utilisé entre les segments lors de la reconstruction du texte
_SEP = "\n\n"


@dataclass
class ParsedDoc:
    """Document parsé, prêt à être chunké."""
    text: str
    source_path: Path
    source_name: str      # nom de la source logique (ex: "Docs NeSSICo")
    metadata: dict        # page count, author, etc.
    locators: List[LocatorSpan] = field(default_factory=list)


def compute_file_hash(path: Path) -> str:
    """Empreinte du contenu d'un fichier (sha256 tronqué à 16 hex).

    Sert de base à l'indexation incrémentale : comparer cette empreinte à
    celle déjà en base permet de savoir si un fichier a réellement changé,
    sans dépendre de la date de modification (peu fiable après un
    déplacement ou une copie — un simple `git checkout` la réinitialise).
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()[:16]


def format_locator(spans: List[LocatorSpan], start: int, end: int) -> str:
    """Repère lisible pour l'intervalle [start, end) — ex. « p. 3 » ou « § 12-15 »."""
    hits = [(k, n) for (s, e, k, n) in spans if s < end and e > start]
    if not hits:
        return ""
    kind = hits[0][0]
    nums = sorted({n for (k, n) in hits if k == kind})
    if not nums:
        return ""
    label = _KIND_LABEL.get(kind, "")
    return f"{label} {nums[0]}" if len(nums) == 1 else f"{label} {nums[0]}-{nums[-1]}"


def _assemble(parts: List[str], kind: str) -> Tuple[str, List[LocatorSpan]]:
    """Recolle les segments et calcule leurs bornes en caractères."""
    spans: List[LocatorSpan] = []
    offset = 0
    for i, part in enumerate(parts, 1):
        spans.append((offset, offset + len(part), kind, i))
        offset += len(part) + len(_SEP)
    return _SEP.join(parts), spans


def parse_pdf(path: Path) -> Tuple[str, List[LocatorSpan]]:
    """PDF → texte via pypdf (léger, pas d'OCR). Localisation : page."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return _assemble(pages, "page")


def parse_docx(path: Path) -> Tuple[str, List[LocatorSpan]]:
    """DOCX → texte via python-docx (paragraphes + tables). Localisation : paragraphe."""
    from docx import Document
    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            parts.append(" | ".join(cells))
    return _assemble(parts, "para")


def _parse_lines(path: Path) -> Tuple[str, List[LocatorSpan]]:
    """Texte brut : on conserve le fichier tel quel, localisation par ligne."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    spans: List[LocatorSpan] = []
    offset = 0
    for i, line in enumerate(text.split("\n"), 1):
        spans.append((offset, offset + len(line), "line", i))
        offset += len(line) + 1  # +1 pour le \n
    return text, spans


def parse_markdown(path: Path) -> Tuple[str, List[LocatorSpan]]:
    """Markdown → texte brut (on garde le markdown, c'est OK pour RAG)."""
    return _parse_lines(path)


def parse_text(path: Path) -> Tuple[str, List[LocatorSpan]]:
    """Fichier texte."""
    return _parse_lines(path)


PARSERS = {
    ".pdf": parse_pdf,
    ".docx": parse_docx,
    ".md": parse_markdown,
    ".txt": parse_text,
}


def parse_file(path: Path, source_name: str = "") -> Optional[ParsedDoc]:
    """Parse un fichier selon son extension. Retourne None si extension non supportée."""
    parser = PARSERS.get(path.suffix.lower())
    if parser is None:
        return None
    try:
        result = parser(path)
    except Exception as e:
        print(f"⚠️  Erreur parsing {path}: {e}")
        return None

    # Rétrocompatibilité : un parser peut ne retourner que le texte
    if isinstance(result, tuple):
        text, locators = result
    else:
        text, locators = result, []

    if not text or not text.strip():
        return None

    kinds = {k for (_, _, k, _) in locators}
    return ParsedDoc(
        text=text,
        source_path=path,
        source_name=source_name,
        locators=locators,
        metadata={
            "filename": path.name,
            "suffix": path.suffix,
            "size_bytes": path.stat().st_size,
            "locator_kind": next(iter(kinds), ""),
            "locator_count": len(locators),
        },
    )
