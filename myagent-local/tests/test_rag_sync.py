"""Sincronización incremental del RAG: Qdrant en memoria y embeddings falsos."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from llama_index.core.embeddings import MockEmbedding
from qdrant_client import QdrantClient

from agent.rag import extract, sources
from agent.rag.qdrant_rag import QdrantBackend

COLLECTION = "test_docs"


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    d = tmp_path / "Documents"
    (d / "sub").mkdir(parents=True)
    (d / "a.md").write_text("Las copias de seguridad se guardan en pidata.\n" * 5)
    (d / "sub" / "b.txt").write_text("El servidor de voz se llama openvoice.\n" * 5)
    (d / ".oculto.txt").write_text("no debe indexarse")
    (d / ".git").mkdir()
    (d / ".git" / "config.txt").write_text("no debe indexarse")
    (d / "foto.jpg").write_bytes(b"\xff\xd8\xff")
    return d


@pytest.fixture
def backend(tmp_path: Path, private_dir: Path) -> QdrantBackend:
    return QdrantBackend(
        collection=COLLECTION,
        manifest_path=tmp_path / "state" / "manifest.json",
        client=QdrantClient(location=":memory:"),
        embed_model=MockEmbedding(embed_dim=8),
    )


def _points_by_file(b: QdrantBackend) -> dict[str, int]:
    if not b._qdrant().collection_exists(COLLECTION):
        return {}
    points, _ = b._qdrant().scroll(COLLECTION, limit=10_000, with_payload=True)
    counts: dict[str, int] = {}
    for p in points:
        counts[p.payload["source_path"]] = counts.get(p.payload["source_path"], 0) + 1
    return counts


def _sync(b: QdrantBackend):
    return b.sync_sources()


def test_first_sync_indexes_supported_visible_files(backend, docs):
    sources.add_source(docs)
    st = _sync(backend)
    assert st.processed == 2 and st.failed == 0
    assert set(_points_by_file(backend)) == {str(docs / "a.md"), str(docs / "sub" / "b.txt")}


def test_unchanged_files_are_skipped(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    st = _sync(backend)
    assert (st.processed, st.unchanged) == (0, 2)


def test_touched_but_identical_file_is_not_reindexed(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    os.utime(docs / "a.md", (1, 1))
    st = _sync(backend)
    assert (st.processed, st.unchanged) == (0, 2)


def test_modified_file_replaces_old_chunks(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    (docs / "a.md").write_text("Contenido nuevo.")
    st = _sync(backend)
    assert st.processed == 1
    points, _ = backend._qdrant().scroll(COLLECTION, limit=100, with_payload=True)
    texts = [p.payload.get("_node_content", "") for p in points if p.payload["source_path"] == str(docs / "a.md")]
    assert len(texts) == 1 and "Contenido nuevo" in texts[0] and "pidata" not in texts[0]


def test_deleted_file_is_removed_from_index(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    (docs / "sub" / "b.txt").unlink()
    st = _sync(backend)
    assert st.removed == 1
    assert set(_points_by_file(backend)) == {str(docs / "a.md")}


def test_removed_source_is_purged(backend, docs, tmp_path):
    other = tmp_path / "Otra"
    other.mkdir()
    (other / "c.md").write_text("otra carpeta")
    sources.add_source(docs)
    sources.add_source(other)
    _sync(backend)
    sources.remove_source(docs)
    st = _sync(backend)
    assert st.removed == 2
    assert set(_points_by_file(backend)) == {str(other / "c.md")}


def test_two_sources_with_same_relative_names_do_not_collide(backend, docs, tmp_path):
    other = tmp_path / "Otra"
    other.mkdir()
    (other / "a.md").write_text("mismo nombre, otra carpeta")
    sources.add_source(docs)
    sources.add_source(other)
    _sync(backend)
    st = _sync(backend)
    assert st.processed == 0 and st.unchanged == 3


def test_missing_source_folder_keeps_its_index(backend, docs, tmp_path):
    sources.add_source(docs)
    _sync(backend)
    moved = tmp_path / "desmontado"
    shutil.move(str(docs), moved)
    st = _sync(backend)
    assert st.removed == 0
    assert len(_points_by_file(backend)) == 2


def test_ingest_of_one_folder_does_not_prune_other_sources(backend, docs, tmp_path):
    other = tmp_path / "Otra"
    other.mkdir()
    (other / "c.md").write_text("otra carpeta")
    sources.add_source(docs)
    sources.add_source(other)
    _sync(backend)
    assert backend.ingest(str(other)) == 0
    assert len(_points_by_file(backend)) == 3


def test_lost_collection_triggers_full_reindex(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    backend._qdrant().delete_collection(COLLECTION)
    st = _sync(backend)
    assert st.processed == 2


def test_unreadable_file_is_recorded_and_not_retried(backend, docs, monkeypatch):
    sources.add_source(docs)
    real = extract.extract_text

    def boom(path):
        if path.name == "a.md":
            raise ValueError("roto")
        return real(path)

    monkeypatch.setattr("agent.rag.qdrant_rag.extract_text", boom)
    st = _sync(backend)
    assert (st.processed, st.failed) == (1, 1)
    st = _sync(backend)
    assert (st.failed, st.unchanged) == (0, 2)


def test_search_returns_source_path(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    results = backend.search("copias de seguridad", k=2)
    assert results and all(r.startswith("[") for r in results)


def test_concurrent_sync_is_rejected(backend, docs):
    import fcntl

    sources.add_source(docs)
    lock = backend.manifest_path.with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="en marcha"):
            _sync(backend)


def test_manifest_lives_outside_repo_and_is_private(backend, docs):
    sources.add_source(docs)
    _sync(backend)
    assert oct(backend.manifest_path.stat().st_mode & 0o777) == "0o600"
    assert oct(backend.manifest_path.parent.stat().st_mode & 0o777) == "0o700"


def test_long_text_is_truncated(backend, docs):
    (docs / "grande.txt").write_text("palabra " * 50_000)
    root, _ = sources.add_source(docs)
    cfg = sources.load_sources()
    cfg.max_text_chars = 1_000
    sources.save_sources(cfg)
    _sync(backend)
    entry = backend._load_manifest()[str(docs / "grande.txt")]
    assert entry["truncated"] is True and entry["chunks"] <= 2


def test_interrupted_sync_keeps_progress_and_does_not_prune(backend, docs, monkeypatch):
    sources.add_source(docs)
    _sync(backend)
    (docs / "nuevo.md").write_text("fichero nuevo")
    real = extract.extract_text

    def stop(path):
        if path.name == "nuevo.md":
            raise SystemExit(143)  # como el SIGTERM de systemctl stop
        return real(path)

    monkeypatch.setattr("agent.rag.qdrant_rag.extract_text", stop)
    (docs / "a.md").write_text("a cambiado")
    with pytest.raises(SystemExit):
        _sync(backend)
    manifest = backend._load_manifest()
    assert str(docs / "sub" / "b.txt") in manifest  # no se podó nada
    assert len(_points_by_file(backend)) == 2


def test_errors_are_retried_when_extractor_improves(backend, docs, monkeypatch):
    sources.add_source(docs)
    real = extract.extract_text

    def boom(path):
        if path.name == "a.md":
            raise ValueError("formato no soportado todavía")
        return real(path)

    monkeypatch.setattr("agent.rag.qdrant_rag.extract_text", boom)
    _sync(backend)
    monkeypatch.setattr("agent.rag.qdrant_rag.extract_text", real)
    assert _sync(backend).processed == 0  # misma versión: no se reintenta
    monkeypatch.setattr("agent.rag.qdrant_rag.EXTRACTOR_VERSION", 99)
    st = _sync(backend)
    assert st.processed == 1 and backend._load_manifest()[str(docs / "a.md")]["status"] == "ok"


def test_changing_embedding_model_on_same_collection_is_refused(backend, docs, tmp_path):
    sources.add_source(docs)
    _sync(backend)
    other = QdrantBackend(
        collection=COLLECTION,
        embedding_model="otro-modelo",
        manifest_path=backend.manifest_path,
        client=backend._qdrant(),
        embed_model=MockEmbedding(embed_dim=8),
    )
    with pytest.raises(RuntimeError, match="se creó con el modelo"):
        other.sync_sources()
    with pytest.raises(RuntimeError, match="se creó con el modelo"):
        other.search("lo que sea")


def test_prefixes_follow_the_model(monkeypatch):
    from agent.config import embed_prefixes

    monkeypatch.delenv("EMBED_QUERY_PREFIX", raising=False)
    monkeypatch.delenv("EMBED_DOC_PREFIX", raising=False)
    assert embed_prefixes("nomic-embed-text:latest") == ("search_query:", "search_document:")
    assert embed_prefixes("bge-m3") == ("", "")
    assert embed_prefixes("desconocido") == ("", "")
    monkeypatch.setenv("EMBED_QUERY_PREFIX", "q:")
    assert embed_prefixes("bge-m3")[0] == "q:"


def test_legacy_manifest_without_signature_means_no_prefixes(backend, docs, monkeypatch):
    import json as _json

    sources.add_source(docs)
    _sync(backend)
    data = _json.loads(backend.manifest_path.read_text())
    data.pop("embedding")
    backend.manifest_path.write_text(_json.dumps(data))
    monkeypatch.setenv("EMBED_QUERY_PREFIX", "")
    monkeypatch.setenv("EMBED_DOC_PREFIX", "")
    backend.embedding_model = "nomic-embed-text"
    backend._check_embedding_model()  # sin prefijos: compatible
    monkeypatch.delenv("EMBED_QUERY_PREFIX")
    monkeypatch.delenv("EMBED_DOC_PREFIX")
    with pytest.raises(RuntimeError):
        backend._check_embedding_model()


def test_legacy_flag_disables_prefixes(monkeypatch):
    from agent.config import embed_prefixes

    monkeypatch.delenv("EMBED_QUERY_PREFIX", raising=False)
    monkeypatch.delenv("EMBED_DOC_PREFIX", raising=False)
    monkeypatch.setenv("MYAGENT_EMBED_LEGACY_NO_PREFIX", "1")
    assert embed_prefixes("nomic-embed-text") == ("", "")
    monkeypatch.setenv("MYAGENT_EMBED_LEGACY_NO_PREFIX", "0")
    assert embed_prefixes("qwen3-embedding:0.6b")[0].endswith("\nQuery:")
