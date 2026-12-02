"""Configuration loader."""
from pathlib import Path
import yaml
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class SourceConfig:
    path: Path
    name: str
    type: Optional[str] = None   # "downloads" active les filtres spéciaux


@dataclass
class Config:
    sources: List[SourceConfig]
    extensions: List[str]
    exclusions: Dict[str, Any]
    embedder: Dict[str, Any]
    vector_store: Dict[str, Any]
    llm: Dict[str, Any]
    retrieval: Dict[str, Any]
    chunking: Dict[str, Any]
    service: Dict[str, Any]

    @classmethod
    def load(cls, path: str = "config.yaml") -> "Config":
        config_path = Path(path)
        if not config_path.exists():
            raise FileNotFoundError(
                f"Config introuvable : {path}. "
                f"Lance `python -m src.cli init` pour la configurer, "
                f"ou copie config.example.yaml en config.yaml."
            )
        with open(config_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        sources = [
            SourceConfig(
                path=Path(s["path"]).expanduser(),
                name=s["name"],
                type=s.get("type"),
            )
            for s in raw["sources"]
        ]

        return cls(
            sources=sources,
            extensions=raw["extensions"],
            exclusions=raw.get("exclusions", {}),
            embedder=raw["embedder"],
            vector_store=raw["vector_store"],
            llm=raw["llm"],
            retrieval=raw["retrieval"],
            chunking=raw["chunking"],
            service=raw["service"],
        )
