"""CLI d'usage. `python -m src.cli --help` pour les options.

Commandes principales :
  - index     : indexe tous les dossiers du config
  - ask       : pose une question
  - eval      : lance le harnais d'évaluation sur tests/eval_questions.yaml
  - status    : affiche l'état de l'index
"""
import click
import os
import sys
from pathlib import Path

# Configuration runtime centralisée : UTF-8 + proxy (localhost direct + proxy
# système Windows propagé pour les appels externes) + HuggingFace offline.
from .runtime_setup import configure
configure()

# Charge .env à la racine du projet si présent (sans dépendance dure à python-dotenv)
def _load_dotenv():
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)

_load_dotenv()

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import track

from .config import Config
from .ingest.parsers import parse_file
from .ingest.chunker import chunk_document
from .index.embedder import get_embedder
from .index.store import VectorStore
from .retrieve.hybrid import HybridRetriever
from .generate.llm import generate_stream
from .service.indexer import diff_files, filter_hashes_under_roots

console = Console()


def _make_store_and_retriever(cfg: Config):
    console.print("[dim]1. Chargement de l'embedder (peut prendre 30-60s)...[/]")
    embedder = get_embedder(
        model_name=cfg.embedder["model"],
        device=cfg.embedder.get("device", "cpu"),
    )
    console.print(f"[green]✓ Embedder chargé ({embedder.dim} dimensions)[/]")

    console.print("[dim]2. Initialisation du VectorStore...[/]")
    store = VectorStore(
        path=cfg.vector_store.get("path", "./data/qdrant"),
        collection=cfg.vector_store["collection"],
        dim=embedder.dim,
        url=cfg.vector_store.get("url"),
        api_key=cfg.vector_store.get("api_key"),
    )
    console.print("[green]✓ VectorStore prêt[/]")

    console.print("[dim]3. Initialisation du HybridRetriever...[/]")
    retriever = HybridRetriever(store, embedder)
    console.print("[green]✓ Retriever prêt[/]")

    return store, retriever, embedder


@click.group()
def cli():
    """Migroo Local — Agent RAG pour ta mémoire individuelle."""
    pass


@cli.command()
@click.option("--config", "-c", default="config.yaml", help="Chemin du config à générer.")
@click.option("--force", is_flag=True, help="Écrase le config existant.")
def init(config, force):
    """Wizard de premier lancement : détecte les dossiers et génère config.yaml."""
    from .ingest.scanner import detect_standard_folders, run_wizard, write_config
    from pathlib import Path as _Path

    if _Path(config).exists() and not force:
        if not click.confirm(f"⚠  {config} existe déjà. Écraser ?", default=False):
            console.print("[yellow]Annulé.[/]")
            return

    console.print("[cyan]Détection des dossiers standards...[/]")
    detected = detect_standard_folders()
    if not detected:
        console.print("[red]Aucun dossier standard détecté. Configure config.yaml manuellement.[/]")
        return

    selected = run_wizard(detected)
    if not selected:
        console.print("[yellow]Aucun dossier sélectionné. Config non écrit.[/]")
        return

    write_config(selected, config)
    console.print(
        "\n[bold green]✓ Configuration terminée[/]\n"
        "Prochaine étape : [cyan]python -m src.cli index[/]"
    )


@cli.command()
@click.option("--config", "-c", default="config.yaml", help="Chemin du config.")
@click.option("--path", "-p", "extra_paths", multiple=True, type=click.Path(exists=True, file_okay=False),
              help="Indexe UNIQUEMENT ce dossier (bypass config.sources). Répétable.")
@click.option("--name", "extra_name", default=None, help="Label pour --path (défaut : nom du dossier).")
@click.option("--reset", is_flag=True, help="Vide la collection avant d'indexer (utile pour tester un dossier seul).")
def index(config, extra_paths, extra_name, reset):
    """Indexe les dossiers du config, ou un dossier ad-hoc via --path."""
    from .config import SourceConfig
    cfg = Config.load(config)
    console.print(Panel.fit("[bold cyan]Migroo Local — Indexation[/]"))

    # Si --path est fourni, on remplace les sources du config
    if extra_paths:
        cfg.sources = [
            SourceConfig(path=Path(p).expanduser().resolve(),
                         name=extra_name or Path(p).name)
            for p in extra_paths
        ]
        console.print(f"[yellow]Mode ad-hoc : {len(cfg.sources)} dossier(s) via --path[/]")

    store, _, embedder = _make_store_and_retriever(cfg)

    if reset:
        store.reset()
        console.print("[yellow]Collection vidée (--reset).[/]")

    # 1. Collecte des fichiers avec exclusions intelligentes
    from .ingest.exclusions import ExclusionFilter, walk_with_exclusions
    exclusion_filter = ExclusionFilter(cfg.exclusions)

    files_to_process = []
    skipped_count = 0
    skip_reasons: dict = {}

    for source in cfg.sources:
        if not source.path.exists():
            console.print(f"⚠️  Dossier introuvable : {source.path}")
            continue
        is_downloads = (source.type == "downloads")
        label = f"[bold]{source.name}[/]" + (" [dim](filtres Downloads)[/]" if is_downloads else "")
        console.print(f"  Scan : {label}  {source.path}")

        for fpath, reason in walk_with_exclusions(
            source.path, exclusion_filter, cfg.extensions,
            is_downloads_source=is_downloads,
        ):
            if reason is None:
                files_to_process.append((fpath, source.name))
            else:
                skipped_count += 1
                short_reason = reason.split(":")[0]
                skip_reasons[short_reason] = skip_reasons.get(short_reason, 0) + 1

    console.print(f"[green]Fichiers retenus : {len(files_to_process)}[/]")
    if skipped_count:
        console.print(f"[dim]Fichiers ignorés : {skipped_count}[/]")
        for reason, count in sorted(skip_reasons.items(), key=lambda x: -x[1])[:5]:
            console.print(f"[dim]  • {reason}: {count}[/]")

    if not files_to_process:
        console.print("[yellow]Aucun fichier à indexer. Vérifie les chemins dans config.yaml.[/]")
        return

    # 2. Indexation incrémentale : ne (re)traiter que les fichiers nouveaux ou
    #    modifiés depuis la dernière indexation. --reset a déjà vidé la
    #    collection ci-dessus, donc tout redevient "nouveau" dans ce cas.
    existing_hashes = {} if reset else filter_hashes_under_roots(
        store.get_indexed_file_hashes(owner="global"),
        [s.path for s in cfg.sources],
    )
    just_paths = [p for p, _ in files_to_process]
    to_process, removed, unchanged_count = diff_files(just_paths, existing_hashes)
    source_name_of = {str(p): name for p, name in files_to_process}

    console.print(
        f"[cyan]Incrémental :[/] {len(to_process)} à (ré)indexer, "
        f"{unchanged_count} inchangé(s) ignoré(s), {len(removed)} disparu(s)"
    )

    for old_path in removed:
        store.delete_by_source_path(old_path, owner="global")
    if removed:
        console.print(f"[dim]  • {len(removed)} fichier(s) purgé(s) de l'index (absents du disque)[/]")

    if not to_process:
        console.print("[bold green]✓ Index déjà à jour, rien à (re)traiter.[/]")
        return

    # 3. Parsing + chunking (uniquement les fichiers à traiter)
    all_chunks = []
    for path, file_hash in track(to_process, description="Parsing..."):
        # Un fichier modifié doit perdre ses anciens chunks avant réinsertion
        # (sinon doublons). No-op si le fichier est nouveau.
        store.delete_by_source_path(str(path), owner="global")
        doc = parse_file(path, source_name=source_name_of[str(path)])
        if doc is None:
            continue
        # La base indexée par le CLI est la base COMMUNE (visible par tous).
        # Les documents personnels passent par l'API (owner = login).
        doc.metadata["owner"] = "global"
        doc.metadata["file_hash"] = file_hash
        chunks = chunk_document(
            doc,
            chunk_size=cfg.chunking["chunk_size"],
            chunk_overlap=cfg.chunking["chunk_overlap"],
        )
        all_chunks.extend(chunks)

    console.print(f"[green]Chunks produits : {len(all_chunks)}[/]")

    # 4. Embedding des children uniquement (les parents ne sont pas recherchés)
    children = [c for c in all_chunks if not c.is_parent]
    parents = [c for c in all_chunks if c.is_parent]
    console.print(f"  • {len(parents)} parents / {len(children)} children")

    child_texts = [c.text for c in children]
    console.print("[cyan]Embedding des children...[/]")
    child_vectors = embedder.embed(child_texts, batch_size=16)

    # Les parents n'ont pas besoin de vrais vecteurs (on ne les recherche pas),
    # mais Qdrant exige un vecteur. On met un vecteur nul normalisé approximatif.
    import numpy as np
    parent_vectors = np.zeros((len(parents), embedder.dim), dtype=np.float32)
    parent_vectors[:, 0] = 1.0  # évite la normalisation ratée

    # 5. Upsert
    console.print("[cyan]Écriture dans Qdrant...[/]")
    store.upsert_chunks(children, child_vectors)
    store.upsert_chunks(parents, parent_vectors)

    console.print(f"[bold green]✓ Indexation terminée. Total chunks en base : {store.count()}[/]")


@cli.command()
@click.argument("question", nargs=-1, required=True)
@click.option("--config", "-c", default="config.yaml")
@click.option("--show-sources/--no-sources", default=True)
def ask(question, config, show_sources):
    """Pose une question. Usage : python -m src.cli ask "ta question"."""
    cfg = Config.load(config)
    question = " ".join(question)

    _, retriever, _ = _make_store_and_retriever(cfg)
    retriever.build_bm25()

    console.print(Panel(f"[bold]{question}[/]", title="Question"))

    chunks = retriever.retrieve(
        question,
        top_k_dense=cfg.retrieval["top_k_dense"],
        top_k_bm25=cfg.retrieval["top_k_bm25"],
        top_k_final=cfg.retrieval["top_k_final"],
    )

    if not chunks:
        console.print("[yellow]Aucun document pertinent trouvé.[/]")
        return

    # Stream la réponse
    console.print("\n[bold cyan]Réponse :[/]")
    full_response = ""
    for token in generate_stream(question, chunks, llm_cfg=cfg.llm):
        console.print(token, end="", style="white")
        full_response += token
    console.print()

    if show_sources:
        console.print("\n[bold cyan]Sources :[/]")
        for i, chunk in enumerate(chunks, 1):
            full_path = chunk["source_path"]
            p = Path(full_path)
            filename = p.name
            directory = str(p.parent)
            payload = chunk.get("payload", {}) or {}
            size_bytes = payload.get("size_bytes")
            size_str = ""
            if isinstance(size_bytes, (int, float)):
                if size_bytes >= 1024 * 1024:
                    size_str = f", {size_bytes / (1024*1024):.1f} Mo"
                elif size_bytes >= 1024:
                    size_str = f", {size_bytes / 1024:.0f} Ko"
                else:
                    size_str = f", {int(size_bytes)} o"

            # URI cliquable file:// (Windows + Unix)
            uri_path = full_path.replace("\\", "/")
            if not uri_path.startswith("/"):
                uri_path = "/" + uri_path
            file_uri = f"file://{uri_path}"

            console.print(f"  [bold][{i}][/] [bold white]{filename}[/]  "
                          f"[dim](source: {chunk['source_name']}, score {chunk['score']:.3f}{size_str})[/]")
            console.print(f"      [dim]Dossier  :[/] {directory}")
            console.print(f"      [dim]Chemin   :[/] [link={file_uri}]{full_path}[/link]")


@cli.command()
@click.option("--config", "-c", default="config.yaml")
def status(config):
    """Affiche l'état de l'index."""
    cfg = Config.load(config)
    store, _, _ = _make_store_and_retriever(cfg)
    total = store.count()
    console.print(Panel(
        f"Chunks en base : [bold]{total}[/]\n"
        f"Collection : {cfg.vector_store['collection']}\n"
        f"Path : {cfg.vector_store['path']}\n"
        f"Modèle embedding : {cfg.embedder['model']}\n"
        f"Provider LLM : {cfg.llm.get('provider', 'ollama')}\n"
        f"Modèle LLM : {cfg.llm['model']}",
        title="État de l'index",
    ))


@cli.command()
@click.option("--config", "-c", default="config.yaml")
@click.option("--file", "-f", default="tests/eval_questions.yaml")
def eval(config, file):
    """Lance le harnais d'évaluation."""
    import yaml
    cfg = Config.load(config)
    eval_path = Path(file)
    if not eval_path.exists():
        console.print(f"[red]Fichier d'évaluation introuvable : {file}[/]")
        return

    with open(eval_path, "r", encoding="utf-8") as f:
        eval_set = yaml.safe_load(f)

    _, retriever, _ = _make_store_and_retriever(cfg)
    retriever.build_bm25()

    total = len(eval_set["questions"])
    retrieval_hits = 0

    for q in eval_set["questions"]:
        question = q["question"]
        expected_files = set(q.get("expected_sources", []))
        chunks = retriever.retrieve(
            question,
            top_k_dense=cfg.retrieval["top_k_dense"],
            top_k_bm25=cfg.retrieval["top_k_bm25"],
            top_k_final=cfg.retrieval["top_k_final"],
        )
        retrieved_files = {Path(c["source_path"]).name for c in chunks}
        hit = bool(expected_files & retrieved_files)
        retrieval_hits += int(hit)
        icon = "✓" if hit else "✗"
        console.print(f"  {icon} {question[:80]}")

    console.print(f"\n[bold]Retrieval hit rate : {retrieval_hits}/{total} ({retrieval_hits/total*100:.1f}%)[/]")


if __name__ == "__main__":
    cli()
