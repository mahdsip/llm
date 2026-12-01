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
    "qwen": "qwen2.5-coder:14b",
    "deepseek": "deepseek-r1:32b",
    "glm": "glm4:9b",            # 9B denso, ~6 GB VRAM (Q4) — recomendado
    "glm-flash": "glm-4.7-flash", # MoE 30B-A3B, ~16 GB VRAM — hardware potente
}

# ---------------------------------------------------------------------------
# Configuración de Ollama y modelo activo
# ---------------------------------------------------------------------------
OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")
MYAGENT_MODEL: str = os.getenv("MYAGENT_MODEL", MODELS["qwen"])

# ---------------------------------------------------------------------------
# Configuración RAG — Qdrant (único backend soportado)
# ---------------------------------------------------------------------------
QDRANT_URL: str = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION: str = os.getenv("QDRANT_COLLECTION", "myagent_docs")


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
RAG_MANIFEST_PATH = Path(
    os.path.expanduser(os.getenv("MYAGENT_RAG_MANIFEST", "~/.local/share/myagent/rag_manifest.json"))
)

# Modelo de embeddings servido por Ollama
EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")

# ---------------------------------------------------------------------------
# Configuración de ingestión RAG
# ---------------------------------------------------------------------------
CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "768"))
CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "100"))
TOP_K: int = int(os.getenv("TOP_K", "6"))
