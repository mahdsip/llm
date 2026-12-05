"""Backend RAG basado en Qdrant + LlamaIndex + Ollama embeddings.

Qdrant fue elegido sobre FAISS porque permite actualizar el índice por
documento: cuando un fichero cambia se borran sus fragmentos antiguos y se
insertan los nuevos, sin reconstruir el resto. FAISS obliga a reconstruir el
índice completo en cada cambio.

Estado de la sincronización: un manifiesto JSON (fuera del repositorio) con,
por cada fichero (ruta absoluta), su tamaño, fecha de modificación, SHA-256 y
resultado. Si la colección de Qdrant no existe, el manifiesto se descarta y se
reindexa todo, para que índice y manifiesto no se desincronicen.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import shutil
import warnings
from dataclasses import dataclass
from pathlib import Path


def _private_nltk_dir() -> None:
    """NLTK se niega a usar datos de carpetas con escritura para el grupo, y la
    caché que trae llama-index dentro del venv lo es cuando la umask es 002.
    Se usa una copia privada (700) en ~/.cache/myagent/nltk_data."""
    if "NLTK_DATA" in os.environ:
        return
    target = Path.home() / ".cache" / "myagent" / "nltk_data"
    if not target.exists():
        import importlib.util

        spec = importlib.util.find_spec("llama_index.core")
        bundled = Path(spec.origin).parent / "_static" / "nltk_cache" if spec and spec.origin else None
        target.parent.mkdir(parents=True, exist_ok=True)
        if bundled and bundled.is_dir():
            shutil.copytree(bundled, target)
        else:
            target.mkdir()
    for p in [target, *target.rglob("*")]:
        p.chmod(0o700 if p.is_dir() else 0o600)
    os.environ["NLTK_DATA"] = str(target)


_private_nltk_dir()

from llama_index.core import Document, VectorStoreIndex  # noqa: E402
from llama_index.core.node_parser import SentenceSplitter  # noqa: E402
from llama_index.vector_stores.qdrant import QdrantVectorStore  # noqa: E402
from qdrant_client import QdrantClient  # noqa: E402

from agent.config import (
    CHUNK_OVERLAP,
    embed_prefixes,
    CHUNK_SIZE,
    EMBEDDING_MODEL,
    OLLAMA_HOST,
    QDRANT_API_KEY,
    QDRANT_COLLECTION,
    QDRANT_URL,
    RAG_MANIFEST_PATH,
    TOP_K,
)
from agent.rag.base import RAGBackend
from agent.rag.extract import EXTRACTOR_VERSION, extract_text
from agent.rag.sources import SourcesConfig, is_under, iter_source_files, load_sources

log = logging.getLogger(__name__)

MANIFEST_VERSION = 2
_CHECKPOINT_EVERY = 20

# qdrant-client avisa al usar API key sobre http; aquí la conexión es a localhost.
warnings.filterwarnings("ignore", message="Api key is used with an insecure connection")


@dataclass
class SyncStats:
    processed: int = 0
    unchanged: int = 0
    empty: int = 0
    failed: int = 0
    removed: int = 0

    def summary(self) -> str:
        return (
            f"procesados={self.processed}, sin cambios={self.unchanged}, "
            f"sin texto={self.empty}, errores={self.failed}, eliminados={self.removed}"
        )


def _doc_id(key: str) -> str:
    return f"file:{key}"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class QdrantBackend(RAGBackend):
    """Indexa carpetas en Qdrant y recupera fragmentos por similitud."""

    def __init__(
        self,
        qdrant_url: str = QDRANT_URL,
        collection: str = QDRANT_COLLECTION,
        ollama_host: str = OLLAMA_HOST,
        embedding_model: str = EMBEDDING_MODEL,
        api_key: str | None = QDRANT_API_KEY,
        manifest_path: Path = RAG_MANIFEST_PATH,
        client: QdrantClient | None = None,
        embed_model=None,
    ) -> None:
        self.qdrant_url = qdrant_url
        self.collection = collection
        self.ollama_host = ollama_host
        self.embedding_model = embedding_model
        self.api_key = api_key
        self.manifest_path = Path(manifest_path)
        self._client = client
        self._embed_model = embed_model

    # ------------------------------------------------------------ conexiones

    def _embed(self):
        if self._embed_model is None:
            from llama_index.embeddings.ollama import OllamaEmbedding

            q_prefix, d_prefix = embed_prefixes(self.embedding_model)
            self._embed_model = OllamaEmbedding(
                model_name=self.embedding_model,
                base_url=self.ollama_host,
                query_instruction=q_prefix or None,
                text_instruction=d_prefix or None,
                ollama_additional_kwargs={"keep_alive": "5m"},
            )
        return self._embed_model

    def _qdrant(self) -> QdrantClient:
        if self._client is None:
            self._client = QdrantClient(url=self.qdrant_url, api_key=self.api_key or None)
        return self._client

    def _store(self) -> QdrantVectorStore:
        return QdrantVectorStore(client=self._qdrant(), collection_name=self.collection)

    def _collection_exists(self) -> bool:
        return self._qdrant().collection_exists(self.collection)

    # ------------------------------------------------------------ manifiesto

    def _embed_signature(self) -> str:
        q, d = embed_prefixes(self.embedding_model)
        return json.dumps([self.embedding_model, q, d], ensure_ascii=False)

    def _read_manifest(self) -> dict:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if data.get("version") != MANIFEST_VERSION or data.get("collection") != self.collection:
            return {}
        return data

    def _load_manifest(self) -> dict:
        return self._read_manifest().get("files", {})

    def _check_embedding_model(self) -> None:
        """Una colección solo puede tener vectores de un modelo (y unos prefijos)."""
        data = self._read_manifest()
        if not data:
            return
        # Manifiestos anteriores a esta comprobación: siempre nomic-embed-text sin prefijos.
        sig = data.get("embedding") or json.dumps(["nomic-embed-text", "", ""])
        if sig != self._embed_signature():
            model = json.loads(sig)[0]
            raise RuntimeError(
                f"La colección {self.collection} se creó con el modelo {model} (o con otros prefijos) "
                f"y ahora se usa {self.embedding_model}. Usa otra colección (QDRANT_COLLECTION) "
                "o borra esta para reindexar."
            )

    def _save_manifest(self, files: dict) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.manifest_path.parent, 0o700)
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"version": MANIFEST_VERSION, "collection": self.collection,
                 "embedding": self._embed_signature(), "files": files},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        tmp.replace(self.manifest_path)

    # ------------------------------------------------------------ sincronización

    def sync(
        self,
        roots: list[Path],
        cfg: SourcesConfig,
        *,
        full: bool = False,
        files: list[Path] | None = None,
    ) -> SyncStats:
        """Sincroniza el índice.

        - Recorre *roots* (o solo *files*, si se indica).
        - Nuevos o modificados: borra sus fragmentos anteriores y los indexa.
        - Sin cambios (mismo tamaño y fecha, o mismo SHA-256): los salta.
        - Borrados o ya excluidos dentro de *roots*: los quita del índice.
        - Con ``full=True`` (``rag sync``) quita además todo lo que no esté en
          ninguna fuente, por ejemplo una carpeta eliminada con ``rag remove``.

        Si una carpeta de *roots* no existe (disco sin montar, por ejemplo), sus
        ficheros no se tocan.
        """
        roots = [Path(r).resolve() for r in roots]
        lock_path = self.manifest_path.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Ya hay una sincronización del RAG en marcha.") from exc
            return self._sync_locked(roots, cfg, full, files)

    def _sync_locked(self, roots, cfg, full, files) -> SyncStats:
        stats = SyncStats()
        exists = self._collection_exists()
        if exists:
            self._check_embedding_model()
        manifest = self._load_manifest() if exists else {}
        if not exists:
            log.info("La colección %s no existe: se indexa todo desde cero.", self.collection)

        store = self._store()
        index = VectorStoreIndex.from_vector_store(store, embed_model=self._embed())
        splitter = SentenceSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
        seen: set[str] = set()
        missing = [r for r in roots if not r.is_dir()]
        for r in missing:
            log.warning("La carpeta no existe, no se toca su índice: %s", r)

        def candidates():
            if files is not None:
                yield from (Path(f).resolve() for f in files)
                return
            for root in roots:
                if root not in missing:
                    yield from iter_source_files(root, cfg)

        try:
            self._scan(candidates(), seen, manifest, store, index, splitter, exists, stats, cfg)
        finally:
            # También si systemd para el servicio: no se pierde el progreso.
            self._save_manifest(manifest)
        exists = exists or self._collection_exists()

        for key in list(manifest):
            if key in seen:
                continue
            p = Path(key)
            if is_under(p, missing):
                continue
            if full or is_under(p, roots):
                if exists:
                    store.delete(ref_doc_id=_doc_id(key))
                del manifest[key]
                stats.removed += 1

        self._save_manifest(manifest)
        log.info("Sincronización completada: %s", stats.summary())
        return stats

    def _scan(self, files, seen, manifest, store, index, splitter, exists, stats, cfg) -> None:
        pending = 0
        for path in files:
            key = str(path)
            seen.add(key)
            try:
                if self._index_file(path, key, manifest, store, index, splitter, exists, stats, cfg):
                    exists = True
                pending += 1
                if pending >= _CHECKPOINT_EVERY:
                    self._save_manifest(manifest)
                    pending = 0
            except Exception as exc:
                stats.failed += 1
                log.warning("Error con %s: %s", key, exc)

    def _index_file(self, path, key, manifest, store, index, splitter, exists, stats, cfg) -> bool:
        """Indexa un fichero si ha cambiado. Devuelve True si ha creado puntos."""
        st = path.stat()
        prev = manifest.get(key)
        if prev and prev.get("status") in ("error", "empty") and prev.get("extractor", 1) < EXTRACTOR_VERSION:
            prev = None  # el extractor ha mejorado: se vuelve a intentar
        if prev and prev.get("size") == st.st_size and prev.get("mtime") == st.st_mtime:
            stats.unchanged += 1
            return False
        digest = _sha256_file(path)
        if prev and prev.get("sha256") == digest:
            prev.update(size=st.st_size, mtime=st.st_mtime)
            stats.unchanged += 1
            return False

        # Se borra siempre antes de insertar: así un corte a mitad de una
        # ejecución anterior no deja fragmentos duplicados.
        if exists:
            store.delete(ref_doc_id=_doc_id(key))
        entry = {"sha256": digest, "size": st.st_size, "mtime": st.st_mtime, "extractor": EXTRACTOR_VERSION}
        try:
            text = extract_text(path).strip()
        except Exception as exc:
            entry.update(status="error", error=str(exc)[:300], chunks=0)
            manifest[key] = entry
            stats.failed += 1
            log.warning("No se pudo leer %s: %s", key, exc)
            return False

        if len(text) > cfg.max_text_chars:
            text = text[: cfg.max_text_chars]
            entry["truncated"] = True
        if not text:
            entry.update(status="empty", chunks=0)
            manifest[key] = entry
            stats.empty += 1
            return False

        doc = Document(
            text=text,
            id_=_doc_id(key),
            metadata={"source_path": key, "file_name": path.name, "sha256": digest},
            excluded_embed_metadata_keys=["source_path", "sha256"],
            excluded_llm_metadata_keys=["sha256"],
        )
        nodes = splitter.get_nodes_from_documents([doc])
        index.insert_nodes(nodes)
        entry.update(status="ok", chunks=len(nodes))
        manifest[key] = entry
        stats.processed += 1
        log.info("Indexado: %s (%d fragmentos)", key, len(nodes))
        return True

    def sync_sources(self) -> SyncStats:
        """`rag sync`: todas las carpetas de rag_sources.yml."""
        cfg = load_sources()
        return self.sync(cfg.sources, cfg, full=True)

    def ingest(self, path: str) -> int:
        """Indexa (o actualiza) una carpeta o un fichero. Devuelve los procesados.

        No modifica rag_sources.yml; el CLI se encarga de añadir la carpeta.
        """
        p = Path(os.path.expanduser(path)).resolve()
        if not p.exists():
            raise FileNotFoundError(f"La ruta no existe: {path}")
        cfg = load_sources()
        if p.is_file():
            return self.sync([], cfg, files=[p]).processed
        return self.sync([p], cfg).processed

    # ------------------------------------------------------------ búsqueda

    def search(self, query: str, k: int = TOP_K) -> list[str]:
        """Recupera los *k* fragmentos más relevantes para *query*, con su origen."""
        if not self._collection_exists():
            return []
        self._check_embedding_model()
        index = VectorStoreIndex.from_vector_store(self._store(), embed_model=self._embed())
        nodes = index.as_retriever(similarity_top_k=k).retrieve(query)
        results = []
        for n in nodes:
            src = n.node.metadata.get("source_path", "")
            results.append(f"[{src}]\n{n.node.get_content()}" if src else n.node.get_content())
        return results

    def stats(self) -> dict:
        """Resumen para `myagent rag list`."""
        manifest = self._load_manifest() if self._collection_exists() else {}
        by_status: dict[str, int] = {}
        for e in manifest.values():
            by_status[e.get("status", "ok")] = by_status.get(e.get("status", "ok"), 0) + 1
        points = self._qdrant().count(self.collection).count if self._collection_exists() else 0
        return {"files": len(manifest), "by_status": by_status, "points": points}
