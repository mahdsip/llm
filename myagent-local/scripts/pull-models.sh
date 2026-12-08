#!/usr/bin/env bash
# scripts/pull-models.sh — Descarga los modelos Ollama necesarios
set -euo pipefail

echo "[pull-models] Descargando modelos de lenguaje ..."
ollama pull gpt-oss:20b
echo "[pull-models] gpt-oss:20b listo."
ollama pull qwen2.5-coder:14b
echo "[pull-models] qwen2.5-coder:14b listo."

ollama pull deepseek-r1:32b
echo "[pull-models] deepseek-r1:32b listo."

ollama pull glm4:9b
echo "[pull-models] glm4:9b listo."

# Descomenta la siguiente línea si tienes 16+ GB de VRAM
# ollama pull glm-4.7-flash

echo "[pull-models] Descargando modelo de embeddings para RAG ..."
ollama pull qwen3-embedding:0.6b
echo "[pull-models] qwen3-embedding:0.6b listo."

echo "[pull-models] Todos los modelos descargados correctamente."
