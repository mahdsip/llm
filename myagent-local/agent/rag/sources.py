"""Carpetas indexadas por el RAG (rag_sources.yml en el Private_Config_Dir).

El fichero guarda rutas reales del usuario, así que vive fuera del
repositorio, junto al resto de la configuración privada.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from agent.homelab.private_config import FILE_MODE, ensure_private_config_dir, private_config_dir
from agent.rag.extract import is_supported

SOURCES_FILE = "rag_sources.yml"
DEFAULT_MAX_FILE_MB = 50
# Límite de texto indexado por fichero (~50.000 tokens, ~30 s de embeddings).
# Evita que una hoja de datos de cientos de MB ocupe horas; se indexa el principio.
DEFAULT_MAX_TEXT_CHARS = 200_000
DEFAULT_EXCLUDE = [
    "*/node_modules/*",
    "*/__pycache__/*",
    "*/site-packages/*",
    "*/~$*",                 # ficheros de bloqueo de Office
    "*(conflicted copy*",    # copias en conflicto de Nextcloud
]

_HEADER = (
    "# Carpetas que indexa `myagent rag sync` (se gestiona con `myagent rag add/remove`).\n"
    "# exclude: patrones glob sobre la ruta completa. Los ficheros y carpetas ocultos\n"
    "# (que empiezan por '.') se ignoran siempre.\n"
    "# max_text_chars: texto máximo indexado por fichero (el resto no se busca).\n"
)


@dataclass
class SourcesConfig:
    sources: list[Path] = field(default_factory=list)
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    max_file_mb: int = DEFAULT_MAX_FILE_MB
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS


def sources_path() -> Path:
    return private_config_dir() / SOURCES_FILE


def _norm(path: str | Path) -> Path:
    return Path(os.path.expanduser(str(path))).resolve()


def load_sources() -> SourcesConfig:
    p = sources_path()
    if not p.exists():
        return SourcesConfig()
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return SourcesConfig(
        sources=[_norm(s) for s in data.get("sources") or []],
        exclude=list(data.get("exclude") or DEFAULT_EXCLUDE),
        max_file_mb=int(data.get("max_file_mb") or DEFAULT_MAX_FILE_MB),
        max_text_chars=int(data.get("max_text_chars") or DEFAULT_MAX_TEXT_CHARS),
    )


def save_sources(cfg: SourcesConfig) -> Path:
    ensure_private_config_dir()
    p = sources_path()
    body = yaml.safe_dump(
        {
            "sources": [str(s) for s in cfg.sources],
            "exclude": cfg.exclude,
            "max_file_mb": cfg.max_file_mb,
            "max_text_chars": cfg.max_text_chars,
        },
        allow_unicode=True,
        sort_keys=False,
    )
    p.write_text(_HEADER + body, encoding="utf-8")
    os.chmod(p, FILE_MODE)
    return p


def add_source(path: str | Path) -> tuple[Path, bool]:
    """Añade *path*. Devuelve (ruta normalizada, si se ha añadido)."""
    root = _norm(path)
    if not root.is_dir():
        raise NotADirectoryError(f"No es una carpeta: {root}")
    cfg = load_sources()
    if root in cfg.sources:
        return root, False
    cfg.sources.append(root)
    save_sources(cfg)
    return root, True


def remove_source(path: str | Path) -> tuple[Path, bool]:
    root = _norm(path)
    cfg = load_sources()
    if root not in cfg.sources:
        return root, False
    cfg.sources.remove(root)
    save_sources(cfg)
    return root, True


def _excluded(path: Path, patterns: list[str]) -> bool:
    s = str(path)
    return any(fnmatch.fnmatch(s, pat) for pat in patterns)


def iter_source_files(root: Path, cfg: SourcesConfig):
    """Ficheros soportados bajo *root*: sin ocultos, sin enlaces simbólicos,
    sin exclusiones y sin pasar de max_file_mb."""
    max_bytes = cfg.max_file_mb * 1024 * 1024
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".") and not _excluded(Path(dirpath, d), cfg.exclude)
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            p = Path(dirpath, name)
            if p.is_symlink() or not is_supported(p) or _excluded(p, cfg.exclude):
                continue
            try:
                if p.stat().st_size > max_bytes:
                    continue
            except OSError:
                continue
            yield p


def is_under(path: Path, roots: list[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)
