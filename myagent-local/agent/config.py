"""Configuración central de myagent.

Lee variables de entorno (con python-dotenv) y expone constantes
usadas por el resto del paquete.

RAG backend: Qdrant (único). FAISS fue descartado porque requiere
reconstruir el índice completo en cada cambio de documentos; Qdrant
soporta upserts incrementales, lo que lo hace adecuado para colecciones
de documentos dinámicas.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Carga .env si existe en el directorio de trabajo o en la raíz del proyecto
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"),
            override=False)

# ---------------------------------------------------------------------------
# Modelos disponibles
# ---------------------------------------------------------------------------
MODELS: dict[str, str] = {
    "gpt-oss": "gpt-oss:20b",    # MoE 20B (3,6B activos): el único que usa bien las tools vía Ollama
    "qwen": "qwen2.5-coder:14b",
    "deepseek": "deepseek-r1:32b",
    "glm": "glm4:9b",            # 9B denso, ~6 GB VRAM (Q4) — recomendado
    "glm-flash": "glm-4.7-flash", # MoE 30B-A3B, ~16 GB VRAM — hardware potente
}

# ---------------------------------------------------------------------------
# Configuración de Ollama y modelo activo
# ---------------------------------------------------------------------------
OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")
# gpt-oss por defecto: qwen2.5-coder y glm4 escriben la llamada a la herramienta
# como texto en vez de ejecutarla. Con documentos largos conviene una variante con
# más contexto (Modelfile con PARAMETER num_ctx 32768) y apuntar MYAGENT_MODEL a ella.
MYAGENT_MODEL: str = os.getenv("MYAGENT_MODEL", MODELS["gpt-oss"])

# ---------------------------------------------------------------------------
# Configuración RAG — Qdrant (único backend soportado)
# ---------------------------------------------------------------------------
QDRANT_URL: str = os.getenv("QDRANT_URL", "http://localhost:6333")


def _read_qdrant_api_key() -> str | None:
    """API key de Qdrant: QDRANT_API_KEY o, si no, la línea
    QDRANT__SERVICE__API_KEY=... de <Private_Config_Dir>/qdrant.env
    (el mismo fichero que usa el servicio de Qdrant)."""
    key = os.getenv("QDRANT_API_KEY")
    if key:
        return key
    private_dir = os.getenv("MYAGENT_HOMELAB_DIR") or os.path.expanduser("~/.config/myagent-homelab")
    try:
        with open(os.path.join(private_dir, "qdrant.env"), encoding="utf-8") as fh:
            for line in fh:
                name, _, value = line.strip().partition("=")
                if name == "QDRANT__SERVICE__API_KEY" and value:
                    return value.strip().strip('"')
    except OSError:
        pass
    return None


QDRANT_API_KEY: str | None = _read_qdrant_api_key()
# Estado de la sincronización (rutas de documentos privados: fuera del repo)


# Modelo de embeddings servido por Ollama
# qwen3-embedding:0.6b: el que mejor encuentra en documentos en español en la
# evaluación del README (74 % de acierto entre los 5 primeros; nomic-embed-text, 21 %).
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "qwen3-embedding:0.6b")
# Prefijos que cada modelo espera en las preguntas y en los documentos.
# Usarlos mal (o no usarlos) empeora la búsqueda de forma notable.
EMBED_PROFILES: dict[str, tuple[str, str]] = {
    "nomic-embed-text": ("search_query:", "search_document:"),
    "embeddinggemma": ("task: search result | query:", "title: none | text:"),
    "qwen3-embedding": (
        "Instruct: Given a search query in Spanish or English, retrieve the document passage that answers it\nQuery:",
        "",
    ),
    "bge-m3": ("", ""),
}


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in text.lower()).strip("_")


# Una colección por modelo de embeddings: cambiar de modelo crea una colección
# nueva y la anterior sigue funcionando hasta que se borre.
QDRANT_COLLECTION: str = os.getenv("QDRANT_COLLECTION") or f"myagent_docs_{_slug(EMBEDDING_MODEL.split(':latest')[0])}"
# Estado de la sincronización (rutas de documentos privados: fuera del repo)
RAG_MANIFEST_PATH = Path(
    os.path.expanduser(
        os.getenv("MYAGENT_RAG_MANIFEST") or f"~/.local/share/myagent/rag_manifest-{QDRANT_COLLECTION}.json"
    )
)


def embed_prefixes(model: str) -> tuple[str, str]:
    """(prefijo de pregunta, prefijo de documento) para *model*.
    EMBED_QUERY_PREFIX / EMBED_DOC_PREFIX los sustituyen si están definidos.
    MYAGENT_EMBED_LEGACY_NO_PREFIX=1: sin prefijos (colecciones creadas antes de usarlos)."""
    if os.getenv("MYAGENT_EMBED_LEGACY_NO_PREFIX") == "1":
        return "", ""
    base = model.split(":")[0]
    q, d = EMBED_PROFILES.get(base, ("", ""))
    return os.getenv("EMBED_QUERY_PREFIX", q), os.getenv("EMBED_DOC_PREFIX", d)

# ---------------------------------------------------------------------------
# Configuración de ingestión RAG
# ---------------------------------------------------------------------------
CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "768"))
CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "100"))
TOP_K: int = int(os.getenv("TOP_K", "6"))
