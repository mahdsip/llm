# myagent

Agente LLM local interactivo en terminal: selección de modelo, React loop con Strands y RAG incremental con Qdrant, todo corriendo en tu propia máquina.

---

## Arquitectura

```
myagent-local/
├── myagent (shell)
│   └── agent/main.py
│           └── Strands Agent  ← React loop
│                   └── OllamaModel
│                           ├── qwen2.5-coder:14b
│                           ├── deepseek-r1:32b
│                           └── glm4:9b
│
(lateral — opcional)
    agent/rag/qdrant_rag.py
            └── Qdrant  ← docker compose --profile optional up qdrant
```

El shell script `myagent` es el punto de entrada. Parsea argumentos, activa el entorno virtual y delega en `agent/main.py`. El agente Python ejecuta el React loop de Strands, llama a los tools definidos con `@tool` y, si se activa `--rag`, conecta con Qdrant para recuperación semántica.

---

## Inicio rápido

### Prerrequisitos

- [Ollama](https://ollama.com) ≥ 0.1.33
- Python 3.11+
- Docker (opcional — solo para Qdrant y OpenWebUI)

### Instalación

```bash
git clone <repo>
cd llm/myagent-local

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

chmod +x myagent
ln -sfn "$PWD/myagent" ~/.local/bin/myagent   # para lanzarlo desde cualquier carpeta
```

### Descargar modelos

```bash
ollama pull gpt-oss:20b        # modelo por defecto
ollama pull qwen2.5-coder:14b
ollama pull deepseek-r1:32b
ollama pull glm4:9b
ollama pull qwen3-embedding:0.6b   # necesario para RAG
```

### Uso

```bash
cd myagent-local
./myagent                              # gpt-oss:20b (por defecto)
./myagent --rag                        # con búsqueda en tus documentos (o MYAGENT_RAG=1 en .env)
./myagent -m qwen                      # Qwen2.5-Coder 14B
./myagent -m deepseek                  # DeepSeek-R1 32B
./myagent -m glm                       # GLM-4 9B
./myagent -m qwen --rag --ingest ./docs/   # con RAG
./myagent -m qwen                      # modo seguro por defecto (confirmación en bash_exec)
./myagent --unsafe -m qwen             # desactiva la confirmación en bash_exec
./myagent --list-models
```

---

### Primera respuesta: precalentamiento

Cada pregunta lleva el prompt del sistema y la descripción de todas las herramientas (unos 5.700 tokens con el MCP del homelab). Procesarlos es lo más lento de la primera respuesta. Al arrancar, `myagent` envía ese mismo comienzo a Ollama en segundo plano pidiendo un solo token; Ollama lo deja en caché y la primera pregunta solo procesa el mensaje del usuario. Medido con `gpt-oss` en una Iris Xe: **67 s → 8 s** si la pregunta llega cuando ya ha terminado (unos 50-60 s tras arrancar). Si preguntas antes, Ollama la pone en cola y aprovecha lo ya procesado. Ollama descarga el modelo tras 5 minutos sin uso (`OLLAMA_KEEP_ALIVE`) y entonces la caché se pierde.

## Modelos disponibles

| Alias | Modelo Ollama | Parámetros | Uso recomendado |
|---|---|---|---|
| `gpt-oss` | `gpt-oss:20b` | 20 B MoE (3,6 B activos) | **Por defecto.** El único de la lista que ejecuta las herramientas de forma fiable vía Ollama |
| `qwen` | `qwen2.5-coder:14b` | 14 B | Código y scripts. Escribe la llamada a la herramienta como texto en vez de ejecutarla |
| `deepseek` | `deepseek-r1:32b` | 32 B | Razonamiento complejo, análisis |
| `glm` | `glm4:9b` | 9 B | General + código, eficiente en VRAM (~6 GB) |
| `glm-flash` | `glm-4.7-flash` | 30B MoE (3B activos) | Alta calidad, requiere ~16 GB VRAM |

Puedes añadir modelos adicionales editando `agent/config.py` sin modificar el script de entrada.

### Descargar GLM

```bash
ollama pull glm4:9b
# o con el script:
cd myagent-local && bash scripts/pull-models.sh
```

---

## Flash Attention

Ollama gestiona Flash Attention automáticamente desde la versión 0.1.33. No existe ningún flag `--flash-attention` en `myagent` porque no es necesario: Ollama lo activa solo cuando detecta soporte en el hardware.

**Cuándo se activa:**

- GPU NVIDIA con CUDA (compute capability ≥ 8.0 recomendado, aunque funciona desde 7.x)
- GPU AMD con ROCm
- Apple Silicon con Metal

**Variables de entorno para control manual:**

| Variable | Valor | Efecto |
|---|---|---|
| `MYAGENT_RAG` | `0` | `1` para tener la búsqueda en documentos sin pasar `--rag`; `--no-rag` la desactiva en una sesión |
| `MYAGENT_WARMUP` | `1` | Al arrancar procesa en segundo plano el prompt del sistema y las herramientas para que la primera respuesta sea rápida (`0` lo desactiva) |
| `OLLAMA_FLASH_ATTENTION` | `1` | Fuerza Flash Attention aunque Ollama no lo detecte |
| `OLLAMA_FLASH_ATTENTION` | `0` | Desactiva Flash Attention explícitamente |

Si tu GPU lo soporta y no ves mejora, prueba `OLLAMA_FLASH_ATTENTION=1 ./myagent -m deepseek`.

---

## React loop — comparativa de frameworks

| Framework | Loop nativo | Soporte Ollama | Complejidad setup | Licencia | Observaciones |
|---|---|---|---|---|---|
| **Strands Agents** | ✅ ReAct built-in | ✅ nativo | Baja | Apache-2.0 | `@tool` decorator, mínimas dependencias |
| LangGraph | ✅ grafo de estados | ✅ via LangChain | Media | MIT | Muy potente, verboso para casos simples |
| LlamaIndex Workflows | ✅ event-driven | ✅ | Media | MIT | Buena integración con RAG propio |
| CrewAI | ✅ multi-agente | ✅ | Media | MIT | Orientado a equipos de agentes, overhead innecesario en single-agent |
| AutoGen | ✅ multi-agente | ⚠️ via adaptador | Alta | MIT | Microsoft; excesivo para un agente local |
| DSPy | ❌ no loop nativo | ⚠️ | Alta | MIT | Optimización de prompts, no orquestación de agentes |

**Por qué Strands:** soporte nativo de Ollama sin capas de abstracción extra, decorador `@tool` para registrar herramientas con una línea, dependencias mínimas (no arrastra LangChain ni LlamaIndex), y licencia Apache-2.0 compatible con uso privado y comercial. Para un agente de terminal single-model es la opción con menor fricción.

---

## RAG con Qdrant

### Por qué Qdrant

Qdrant permite actualizar el índice documento a documento: cuando un fichero cambia se borran sus fragmentos y se insertan los nuevos, sin tocar el resto. Esto encaja con colecciones de documentos que evolucionan (notas, código fuente, documentación viva).

### Por qué no FAISS

**FAISS y documentos dinámicos:** FAISS almacena el índice en ficheros binarios planos. Cuando un documento cambia, es necesario reconstruir el índice completo (no hay upserts parciales). Para colecciones de documentos que cambian con frecuencia esto es costoso en tiempo y cómputo. Qdrant, en cambio, soporta upserts incrementales — solo los documentos nuevos o modificados necesitan ser re-ingestados.

### Arrancar Qdrant

Dos opciones:

- **Binario oficial como servicio de usuario** (sin Docker ni sudo). Es lo que usa el autor: build `musl` (la `gnu` pide una glibc más nueva que Ubuntu 24.04) en `~/.local/bin/qdrant`, datos en `~/.local/share/qdrant` y `~/.config/systemd/user/qdrant.service`. Escucha solo en `127.0.0.1` y exige API key.
- **Docker**: `docker compose --profile optional up qdrant`.

La API key va en `<Private_Config_Dir>/qdrant.env` (permisos `600`) con la línea `QDRANT__SERVICE__API_KEY=...`. El servicio la carga con `EnvironmentFile=` y `myagent` la lee del mismo fichero (o de `QDRANT_API_KEY`). Sin API key, cualquier usuario del equipo podría leer el índice por `localhost`.

### Carpetas indexadas y sincronización

```bash
./myagent rag add ~/Documents     # añade una carpeta a las fuentes
./myagent rag list                # fuentes, formatos y estado del índice
./myagent rag sync                # indexa lo nuevo o modificado y borra lo eliminado
./myagent rag remove ~/Documents  # sus fragmentos se borran en el próximo sync
```

Las fuentes se guardan en `<Private_Config_Dir>/rag_sources.yml` (rutas reales: fuera del repositorio). `--ingest CARPETA` sigue funcionando: añade la carpeta a las fuentes, la indexa y abre el chat con `--rag`.

Cómo se mantiene al día el índice:

- **Nuevo o modificado:** se borran sus fragmentos anteriores y se indexa otra vez. Primero se comparan tamaño y fecha; si cambian, el SHA-256.
- **Borrado, movido o excluido:** sus fragmentos se eliminan del índice.
- **Carpeta quitada con `rag remove`:** todos sus fragmentos se eliminan en el siguiente `rag sync`.
- **Carpeta que no existe en ese momento** (disco sin montar): no se toca su índice.
- **Interrupción** (`systemctl stop`, Ctrl+C): se guarda el progreso y no se borra nada; la siguiente ejecución continúa.
- **Colección perdida en Qdrant:** se reindexa todo desde cero.

El estado vive en `~/.local/share/myagent/rag_manifest.json` (`MYAGENT_RAG_MANIFEST`), con permisos `600`.

**Formatos:** `.txt .md .rst .csv .tsv .log`, `.pdf`, `.docx`, `.xlsx .xlsm .xls` y `.pptx` con librerías Python; `.doc .odt .rtf .ods .odp .ppt` convirtiéndolos antes con LibreOffice (`soffice --headless`; para las presentaciones hace falta `libreoffice-impress`). Los PDF que pypdf no puede leer se intentan con `pdftotext` (poppler), y los `.xls` que en realidad son HTML o "XML Spreadsheet 2003" se leen como tales. Se ignoran los ficheros y carpetas ocultos, los enlaces simbólicos, los bloqueos de Office (`~$*`) y las copias en conflicto de Nextcloud. Límites por fichero, configurables en `rag_sources.yml`: `max_file_mb` (50) y `max_text_chars` (200.000; se indexa el principio del texto). Los PDF escaneados sin capa de texto quedan como "sin texto": no hay OCR. Los PDF con contraseña se registran como error. Cuando el extractor aprende a leer algo nuevo (`EXTRACTOR_VERSION` en `agent/rag/extract.py`), los ficheros que dieron error o salieron sin texto se reintentan en el siguiente `rag sync`.

**Secretos.** El índice se puede citar en las respuestas del agente, así que conviene excluir ficheros con claves (`exclude` en `rag_sources.yml`). Las exclusiones por defecto no los cubren: cada uno sabe dónde guarda los suyos.

**Coste:** ver la velocidad de cada modelo en la tabla de abajo. Una primera indexación de varios miles de documentos lleva horas (unas 7 h para 36.600 fragmentos con `qwen3-embedding`); las siguientes solo procesan lo que ha cambiado (segundos o minutos).

Para ejecutarlo a diario, un timer de systemd de usuario puede lanzar `myagent rag sync` con prioridad baja (`Nice=15`, `IOSchedulingClass=idle`) y `Persistent=true`. Si el equipo se suspende solo, conviene envolverlo en `systemd-inhibit --what=sleep --mode=block`: el bloqueo existe solo mientras dura ese proceso.

### Modelo de embeddings

`qwen3-embedding:0.6b` vía Ollama (1024 dimensiones), con su instrucción de búsqueda delante de cada pregunta. Cada modelo tiene sus prefijos en `EMBED_PROFILES` (`agent/config.py`); usarlos mal o no usarlos empeora mucho la búsqueda.

**Cómo se eligió.** Sobre fragmentos reales del índice del autor (mayoritariamente en español): 80 fragmentos objetivo de ficheros distintos y 1.000 distractores. Un LLM local (`gpt-oss`) escribió para cada objetivo la pregunta que alguien haría para encontrarlo, y se midió si el fichero correcto sale primero o entre los 5 primeros. Todo en local; el script no imprime contenido de documentos.

| Modelo | Primero | Top 5 | MRR@10 | Velocidad de indexado* |
|---|---|---|---|---|
| `nomic-embed-text` (sin prefijos) | 11 % | 21 % | 0,15 | 2,8 frag/s |
| `nomic-embed-text` (con prefijos) | 15 % | 24 % | 0,19 | 2,9 frag/s |
| BM25 (solo palabras clave) | 36 % | 59 % | 0,45 | — |
| `embeddinggemma` | 48 % | 68 % | 0,56 | 3,0 frag/s |
| `bge-m3` | 51 % | 68 % | 0,58 | 1,2 frag/s |
| **`qwen3-embedding:0.6b`** | **54 %** | **74 %** | **0,63** | 1,5 frag/s |

\* i9-12900HK con la Iris Xe por Vulkan, fragmentos de ~768 tokens.

- `nomic-embed-text` está entrenado sobre todo en inglés y apenas encuentra nada en documentos en español.
- Combinar `qwen3-embedding` con BM25 (fusión de rankings) lo **empeora** (69 % en el top 5), así que no se usa búsqueda híbrida.
- `embeddinggemma` es la alternativa si importa la velocidad: indexa el doble de rápido con un 6 % menos de acierto.

**Cambiar de modelo.** Cada modelo tiene su propia colección (`myagent_docs_<modelo>`) y su manifiesto, así que la colección anterior sigue funcionando mientras se indexa la nueva. Si se intenta buscar o sincronizar una colección con otro modelo o con otros prefijos, `myagent` se niega con un error en vez de devolver resultados sin sentido.

---

## Comparativa de backends RAG

| Backend | Tipo | Persistencia | Ingest incremental | Servidor requerido | Escalabilidad | Licencia | Cuándo usarlo |
|---|---|---|---|---|---|---|---|
| **FAISS** | In-process | Ficheros binarios | ❌ rebuild completo | No | Millones de vecs (estático) | MIT | Colecciones estáticas, prototipado rápido |
| **Qdrant** | Server/Docker | Base de datos | ✅ upserts | Sí (Docker) | Alta, filtrado avanzado | Apache-2.0 | **Este proyecto** — docs dinámicos |
| **ChromaDB** | In-process/Server | SQLite/servidor | ✅ | Opcional | Media | Apache-2.0 | Prototipado, fácil setup |
| **Milvus** | Server | Base de datos | ✅ | Sí (pesado) | Muy alta | Apache-2.0 | Producción a gran escala |
| **pgvector** | PostgreSQL ext | PostgreSQL | ✅ | Sí (Postgres) | Media-alta | PostgreSQL License | Ya tienes Postgres en tu stack |
| **LanceDB** | In-process | Ficheros Lance | ✅ | No | Alta | Apache-2.0 | Alternativa moderna a FAISS con upserts |

**Recomendación:** para este proyecto (documentos que cambian) se eligió Qdrant por sus upserts incrementales y su filtrado avanzado por metadatos. Si no quieres levantar un servidor Docker, LanceDB es la mejor alternativa a FAISS con soporte de upserts y sin proceso externo.

---

## Servicios opcionales

Los servicios opcionales (Qdrant y OpenWebUI) están definidos en `docker-compose.yml` bajo el perfil `optional`, de forma que `docker compose up` sin argumentos no los arranca.

```bash
# Solo Qdrant
docker compose --profile optional up qdrant

# Solo OpenWebUI
docker compose --profile optional up openwebui

# Ambos
docker compose --profile optional up
```

OpenWebUI queda disponible en `http://localhost:3000` y se conecta automáticamente al servidor Ollama local.

---

## RAG como microservicio HTTP (alternativa no utilizada)

### ¿Qué es el enfoque de microservicio RAG?

En lugar de llamar al RAG directamente como librería Python, existe un patrón alternativo que consiste en exponer el RAG como una API HTTP independiente (FastAPI) que el agente consulta por red. Este era el enfoque del directorio `model-rag-local/ragapi/`.

### Arquitectura comparada

```
# Enfoque actual (librería directa)
[myagent (Strands)] ──import──> [QdrantBackend] ──> [Qdrant :6333]

# Enfoque microservicio
[myagent (Strands)] ──HTTP POST /query──> [ragapi (FastAPI :8000)] ──> [Qdrant :6333]
```

### Ventajas del microservicio

- Múltiples agentes o aplicaciones pueden compartir el mismo índice RAG sin duplicar lógica
- El servicio RAG puede escalarse independientemente del agente
- Permite exponer el RAG a aplicaciones externas (web, móvil, otros servicios)
- Aislamiento de fallos: si el RAG falla, el agente puede degradarse graciosamente
- Posibilidad de cachear respuestas HTTP

### Inconvenientes del microservicio

- Requiere un container Docker adicional (más infraestructura para una herramienta de terminal)
- Latencia de red añadida en cada búsqueda (aunque es localhost)
- El LLM está duplicado: LlamaIndex usa un LLM para generar la respuesta RAG, y Strands usa otro para el agente
- Mayor complejidad operacional: hay que gestionar el ciclo de vida de otro servicio
- Para un uso personal en terminal, la API HTTP no aporta valor real

### Por qué no lo usamos

- `myagent` es una herramienta de terminal con un único consumidor (el propio agente)
- No hay necesidad de compartir el índice RAG con otras aplicaciones
- Añadir un microservicio HTTP entre el agente y Qdrant sería complejidad sin beneficio
- El diseño de librería directa es más simple, más rápido y suficiente para el caso de uso

### Cuándo tendría sentido usarlo

- Si otros servicios (web, API pública, OpenWebUI) necesitan acceder al mismo índice RAG
- En entornos de producción con múltiples consumidores
- Si se quiere exponer el RAG como servicio independiente con su propio ciclo de vida

Referencia: el código de ejemplo del microservicio está disponible en `model-rag-local/ragapi/`.

---

## Seguridad — advertencia sobre `bash_exec`

El agente dispone de la herramienta `bash_exec`, que puede ejecutar cualquier comando de shell con los permisos del usuario que invoca `myagent`. El agente decide de forma autónoma qué comandos ejecutar en función de la conversación.

**Esto significa que el agente puede:**
- Leer, modificar o eliminar ficheros del sistema de ficheros.
- Ejecutar procesos arbitrarios.
- Acceder a la red desde la terminal.

**Modo seguro (predeterminado) y `--unsafe`**

Cada acción se clasifica como **lectura** o **escritura** antes de ejecutarse:

| Tipo | Ejemplos | Pregunta |
|---|---|---|
| Lectura | `ls`, `cat`, `grep`, `df`, `systemctl status`, `git log`, herramientas MCP de consulta | `[s/N/siempre]`: con `siempre` no se vuelve a preguntar por lecturas en esa conversación (el comando se sigue mostrando) |
| Escritura | `file_write`, `scp`, redirecciones `>`/`>>`, `rm`, `git commit`, `systemctl restart`, MCP que modifican (`ha_control`, `nc_add_task`…) | `[s/N]` **siempre** |
| Destructiva | `rm -rf`, `reboot`, `mkfs`, cortafuegos, usuarios… | `[s/N]` siempre, también con `--unsafe` |

La clasificación es conservadora: un comando es de lectura solo si cada tramo (`|`, `&&`, `;`) empieza por un programa de una lista de solo lectura, sin opciones que escriban (`sed -i`, `find -delete`, `git branch -D`…) y sin redirecciones a fichero. Cualquier otra cosa (`sudo`, `$(…)`, `curl`, `python -c`, programas desconocidos) cuenta como escritura. En las herramientas MCP decide el nombre: un verbo de escritura (`add`, `create`, `control`, `complete`…) o un nombre desconocido cuentan como escritura. Implementación y listas: `agent/homelab/safety.py` e `is_read_only_mcp_tool` en `agent/homelab/mcp_tools.py`.

`--unsafe` desactiva las preguntas salvo para las acciones destructivas: `./myagent --unsafe -m qwen`. El flag `--safe` se conserva como alias obsoleto sin efecto.

`bash_exec` está diseñado para uso **local y personal**, con el usuario presente en la sesión. No lo expongas a entradas no confiables ni lo ejecutes en servidores compartidos o con permisos elevados. El timeout de 30 s y el truncado de salida limitan el impacto de bucles o salidas masivas, pero no la superficie de ataque general.

---

## Agente de homelab (SSH, MCP, doctor)

`myagent` también administra los Raspberry Pi del homelab por SSH y consume servidores MCP. En este repositorio solo hay **marcadores de posición**: nombres `*.local`, sin IPs ni valores reales. Los valores reales viven en el `Private_Config_Dir`, fuera de cualquier repositorio git.

> El contenido de las Homelab_Notes (carpeta `homelab` de NextCloudPi) **no se almacena en este repositorio**. Su ruta local se indica con `MYAGENT_HOMELAB_NOTES_PATH` o con el fichero `notes_path` dentro del `Private_Config_Dir`.

### Instalación

```bash
cd myagent-local
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
chmod +x myagent
./myagent host init      # crea hosts.yml desde hosts.example.yml
./myagent doctor         # comprueba la configuración
```

### Configuración SSH

| Subcomando | Función |
|---|---|
| `./myagent ssh-setup [ALIAS...] [--harden]` | Instala la Admin_Key SSH en los Pi_Host del inventario (por defecto, todos). `--harden` desactiva la autenticación por contraseña tras verificar la clave. |
| `./myagent mcp-key-setup ALIAS` | Instala la MCP_Key en el host del servidor MCP con comando forzado (clave restringida) y fija `known_hosts`. |
| `./myagent discover-hosts [--network CIDR]` | Descubre hosts SSH `.local` (por defecto la /24 local) y añade los seleccionados al inventario. |
| `./myagent host init [--force]` | Crea `hosts.yml` en el `Private_Config_Dir` a partir de `hosts.example.yml`. `--force` sobrescribe uno existente. |

La Admin_Key (`id_ed25519_myagent_admin`, sobrescribible con `MYAGENT_ADMIN_KEY`) y la MCP_Key (`id_ed25519_myagent_mcp`) son claves distintas.

### Configuración MCP

Los servidores MCP se alcanzan por SSH con transporte stdio hacia `mcpserver.local`, usando la MCP_Key restringida por comando forzado (solo puede lanzar el servidor MCP, sin shell). La configuración está en `<Private_Config_Dir>/mcp_servers.yml`; la plantilla es `myagent-local/mcp_servers.example.yml`:

```yaml
- alias: mcpserver
  hostname: mcpserver.local
  ssh_user: familia-mcp
  mcp_key_path: ~/.ssh/id_ed25519_myagent_mcp
  known_hosts_path: ~/.config/myagent-homelab/known_hosts.mcpserver
  command: /opt/familia-mcp/venv/bin/familia-mcp
  timeout_seconds: 20
```

Pasos: copia la plantilla al `Private_Config_Dir`, ajusta los valores, ejecuta `./myagent mcp-key-setup mcpserver` y verifica con `./myagent list-tools` (lista las herramientas MCP por servidor).

Notas:

- El `alias` debe ser idéntico en `hosts.yml` y en `mcp_servers.yml` (en los ejemplos, `mcpserver`).
- `ssh_user: familia-mcp` es el usuario de servicio MCP (marcador de posición), distinto del usuario administrador de `hosts.yml`.
- `mcp-key-setup` entra con la Admin_Key como usuario administrador y, mediante `sudo`, añade la clave MCP restringida (`restrict,command="..."`) al `~familia-mcp/.ssh/authorized_keys` del usuario MCP. Nunca sobrescribe el fichero: conserva las claves existentes, como la clave del proxy OVOS.

### Private_Config_Dir y copia de seguridad

Ubicación: `~/.config/myagent-homelab` por defecto, o la ruta de `MYAGENT_HOMELAB_DIR`. Debe estar fuera de cualquier repositorio git (si no, el agente se niega a usarlo). Permisos: directorio `700`, ficheros `600`.

La Existing_Backup debe incluir (lista de `doctor.backup_paths()`):

- el propio `Private_Config_Dir`
- `<Private_Config_Dir>/hosts.yml`
- `<Private_Config_Dir>/mcp_servers.yml`
- `<Private_Config_Dir>/.env`
- `~/.ssh/config` (fragmentos de configuración SSH, no claves)
- `<Private_Config_Dir>/audit.log`

**Las claves privadas SSH quedan excluidas** de la lista y no deben copiarse a la copia de seguridad.

La copia de seguridad hacia `pidata.local` **ya existe**. El agente nunca crea ni restaura copias de seguridad; `doctor` solo comprueba que está accesible y muestra qué rutas debe cubrir.

### `doctor`

```bash
./myagent doctor
```

Comprueba Ollama, claves SSH, inventario, servidores MCP, permisos del `Private_Config_Dir`, el hook pre-commit y la copia de seguridad. Muestra `PASS`/`FAIL` por comprobación, el comando de arreglo (`fix:`) para cada fallo y las rutas que debe incluir la Existing_Backup.

### `install-profile` (steering global de Kiro)

```bash
./myagent install-profile [--force]
```

Instala el perfil de steering `homelab-profile.md` en `~/.kiro/steering` (steering global de Kiro). `--force` sobrescribe sin preguntar.

### Secret_Scanner

| Subcomando | Función |
|---|---|
| `./myagent repo-setup [RUTA]` | Instala el hook pre-commit del Secret_Scanner en el repositorio (por defecto, el directorio actual). El hook bloquea commits con secretos. |
| `./myagent scan-history [RUTA]` | Busca secretos en todo el historial git. |

Ejemplo: `./myagent repo-setup .` y después `./myagent scan-history .`.

### Modo seguro y `--unsafe`

El modo seguro es el predeterminado: las lecturas preguntan `[s/N/siempre]` (con `siempre`, solo una vez por conversación) y las escrituras y comandos destructivos preguntan siempre. `--unsafe` desactiva las preguntas salvo las destructivas. Ver *Seguridad*.

---

## Variables de entorno

Crea un fichero `.env` en la raíz del proyecto a partir de la plantilla:

```bash
cd myagent-local && cp .env.example .env
```

Todas las variables son opcionales; los valores por defecto funcionan para un uso estándar.

| Variable | Por defecto | Descripción |
|---|---|---|
| `OLLAMA_HOST` | `http://localhost:11434` | URL del servidor Ollama |
| `OLLAMA_FLASH_ATTENTION` | _(no definida)_ | `1` para forzar Flash Attention, `0` para desactivarla |
| `MYAGENT_MODEL` | `gpt-oss:20b` | Modelo Ollama completo (o alias) usado cuando no se pasa `-m`. Ollama usa por defecto un contexto corto; para documentos largos, crea una variante con `PARAMETER num_ctx 32768` y pon aquí su nombre |
| `QDRANT_URL` | `http://localhost:6333` | URL completa del servidor Qdrant |
| `QDRANT_COLLECTION` | `myagent_docs_<modelo>` | Nombre de la colección de vectores (una por modelo de embeddings) |
| `QDRANT_API_KEY` | _(de `<Private_Config_Dir>/qdrant.env`)_ | API key de Qdrant |
| `MYAGENT_RAG_MANIFEST` | `~/.local/share/myagent/rag_manifest-<colección>.json` | Estado de la sincronización del RAG |
| `EMBED_QUERY_PREFIX` / `EMBED_DOC_PREFIX` | _(según el modelo)_ | Sustituyen los prefijos de `EMBED_PROFILES` |
| `MYAGENT_EMBED_LEGACY_NO_PREFIX` | _(no definida)_ | `1` para usar colecciones creadas sin prefijos |
| `EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | Modelo de embeddings (vía Ollama) |
| `CHUNK_SIZE` | `768` | Tamaño de chunk en tokens para ingestión |
| `CHUNK_OVERLAP` | `100` | Solapamiento entre chunks consecutivos |
| `TOP_K` | `6` | Número de fragmentos recuperados en cada consulta RAG |
| `MYAGENT_HOMELAB_DIR` | `~/.config/myagent-homelab` | Private_Config_Dir (fuera de cualquier repositorio git) |
| `MYAGENT_HOMELAB_NOTES_PATH` | _(no definida)_ | Ruta local de las Homelab_Notes |
| `MYAGENT_ADMIN_KEY` | `~/.ssh/id_ed25519_myagent_admin` | Ruta de la Admin_Key SSH |

---

## Estructura del proyecto

```
llm/
├── myagent-local/
│   ├── myagent                    # Punto de entrada: shell script
│   ├── agent/
│   │   ├── main.py                # Inicialización del agente Strands
│   │   ├── config.py              # Mapa alias → modelo Ollama, defaults
│   │   ├── tools.py               # Tools: bash_exec, file_read, file_write, list_dir, rag_search
│   │   └── rag/
│   │       ├── base.py            # Interfaz abstracta RAGBackend
│   │       ├── extract.py         # Texto de PDF, Word, Excel, PowerPoint y LibreOffice
│   │       ├── sources.py         # Carpetas indexadas (rag_sources.yml) y filtros
│   │       └── qdrant_rag.py      # Sincronización incremental y búsqueda en Qdrant
│   ├── scripts/
│   │   └── pull-models.sh         # Descarga de modelos Ollama
│   ├── docker-compose.yml         # Servicios opcionales: Qdrant, OpenWebUI
│   ├── requirements.txt           # Dependencias Python
│   └── .env.example               # Plantilla de variables de entorno
└── README.md                      # Este fichero
```
