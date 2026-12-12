"""Punto de entrada CLI de myagent.

Uso:
    myagent [--model/-m <modelo>] [--rag] [--ingest <directorio>] [--list-models] [--unsafe]
    myagent <subcomando> ...   (ssh-setup, mcp-key-setup, discover-hosts, host init,
                                list-tools, doctor, install-profile, repo-setup, scan-history)

Ejemplos:
    myagent                          # usa el modelo por defecto (qwen)
    myagent -m deepseek              # cambia a DeepSeek-R1-32B
    myagent -m glm                   # cambia a GLM-4 9B
    myagent -m qwen --rag            # activa búsqueda en documentos locales
    myagent --ingest ~/docs --rag    # indexa ~/docs y activa RAG
    myagent --unsafe -m qwen         # desactiva la confirmación previa (modo seguro por defecto)
    myagent --list-models            # muestra modelos disponibles
"""

import argparse
import os
import sys

from rich.console import Console
from rich.table import Table

from agent.config import MODELS, MYAGENT_MODEL, OLLAMA_HOST

console = Console()

SYSTEM_PROMPT = """Eres el asistente local del usuario, especializado en programación y tareas técnicas.

Tienes acceso a las siguientes herramientas:
- **bash_exec**: ejecuta comandos de shell en la máquina del usuario. En modo seguro (por defecto) pide confirmación antes de ejecutar.
- **file_read**: lee el contenido de ficheros locales (hasta 50 KB).
- **file_write**: crea o sobreescribe ficheros. Úsalo solo cuando el usuario pida explícitamente crear o modificar un fichero.
- **list_dir**: lista el contenido de un directorio mostrando tipo, tamaño y nombre de cada entrada.
- **rag_search** (disponible solo si se activó --rag): busca en la colección de documentos locales indexados. Úsala cuando la pregunta pueda estar respondida por los documentos del usuario.

Directrices:
- Usa bash_exec para comprobar el entorno, ejecutar código o resolver dudas sobre el sistema.
- Usa file_read para inspeccionar ficheros concretos cuando el usuario lo solicite.
- Usa file_write para crear o modificar ficheros cuando el usuario lo pida explícitamente; no lo uses de forma proactiva.
- Usa list_dir para explorar la estructura de directorios cuando necesites orientarte en el sistema de ficheros.
- Usa rag_search antes de responder preguntas que puedan depender de documentos locales.
- No inventes información que no esté respaldada por el contexto recuperado o por conocimiento real.
- Si una herramienta no encuentra información suficiente, dilo claramente.
- Responde en español salvo que el usuario pida otro idioma.
- Sé conciso y técnico. Prefiere ejemplos de código sobre explicaciones largas.

Homelab:
- La documentación privada ampliada del homelab reside en la carpeta `homelab` de la instancia NextCloudPi del usuario. Si el usuario pregunta por detalles privados que no conoces (contraseñas, IPs, rutas, configuraciones), indícale que consulte esas notas; no inventes valores.
- Refiérete siempre a las Raspberry Pi por su alias del inventario, nunca por IP ni por hostname, tanto al llamar herramientas como en tus respuestas.
- Si el usuario nombra una Pi por su rol (por ejemplo "la Pi de monitorización"), resuélvela al alias que tenga ese rol en el inventario. Si más de un alias tiene ese rol, pide al usuario que elija entre ellos; no adivines.
- **remote_exec**, **remote_file_transfer**, **deploy_plan** y **deploy_smoke_check** (solo si hay inventario) operan sobre un alias del inventario. Las herramientas MCP (si las hay) indican su servidor entre corchetes en la descripción."""

NOTES_ENV_VAR = "MYAGENT_HOMELAB_NOTES_PATH"
NOTES_CONFIG_FILENAME = "notes_path"


def _resolve_model(model_arg: str | None) -> str:
    """Resuelve alias de modelo ('qwen', 'deepseek') o acepta el nombre completo."""
    if model_arg is None:
        return MYAGENT_MODEL
    return MODELS.get(model_arg, model_arg)


def _print_models() -> None:
    """Imprime la tabla de modelos disponibles."""
    table = Table(title="Modelos disponibles", show_lines=True)
    table.add_column("Alias", style="cyan", no_wrap=True)
    table.add_column("Modelo Ollama", style="green")
    table.add_column("Descripción")

    table.add_row(
        "gpt-oss",
        "gpt-oss:20b",
        "gpt-oss 20B — MoE (3,6B activos), usa bien las herramientas; modelo por defecto",
    )
    table.add_row(
        "qwen",
        "qwen2.5-coder:14b",
        "Qwen 2.5 Coder 14B — optimizado para código, 14B parámetros",
    )
    table.add_row(
        "deepseek",
        "deepseek-r1:32b",
        "DeepSeek-R1 32B — razonamiento avanzado con cadenas <think>, 32B parámetros",
    )
    table.add_row(
        "glm",
        "glm4:9b",
        "GLM-4 9B — modelo chino/inglés denso, buen rendimiento en código, ~6 GB VRAM",
    )
    table.add_row(
        "glm-flash",
        "glm-4.7-flash",
        "GLM-4.7 Flash — MoE 30B-A3B (3B activos), requiere ~16 GB VRAM",
    )
    console.print(table)
    console.print(
        "\n[dim]Puedes usar también cualquier nombre de modelo Ollama directamente con -m.[/dim]"
    )


def _build_parser() -> argparse.ArgumentParser:
    description = """myagent — Agente LLM local en terminal (Strands + Ollama)

Modelos disponibles:
  qwen       qwen2.5-coder:14b    Código y scripting (14B, ~10 GB VRAM)
  deepseek   deepseek-r1:32b      Razonamiento complejo (32B, ~20 GB VRAM)
  glm        glm4:9b              General + código (9B, ~6 GB VRAM)
  glm-flash  glm-4.7-flash        MoE 30B-A3B, alta calidad (~16 GB VRAM)

Herramientas disponibles en el agente:
  bash_exec   Ejecuta comandos de shell
  file_read   Lee ficheros (hasta 50 KB)
  file_write  Crea o sobreescribe ficheros
  list_dir    Lista el contenido de un directorio
  rag_search  Búsqueda semántica en documentos (solo con --rag)

Ejemplos:
  myagent                                    Inicia con modelo por defecto (qwen)
  myagent -m deepseek                        Usa DeepSeek-R1 32B
  myagent -m glm                             Usa GLM-4 9B
  myagent --rag                              Activa búsqueda en documentos
  myagent --ingest ~/docs -m qwen --rag      Indexa ~/docs y activa RAG
  myagent --unsafe -m qwen                   Desactiva la confirmación previa de comandos
  myagent --list-models                      Muestra modelos y sale

Modo seguro (por defecto):
  Cada llamada a bash_exec muestra el comando y espera confirmación [s/N]
  antes de ejecutarlo. Usa --unsafe para desactivarlo (los comandos destructivos
  siguen pidiendo confirmación). --safe se acepta como alias sin efecto.

Subcomandos (los ejecuta el usuario; ninguno se ejecuta automáticamente):
  ssh-setup [ALIAS...] [--harden]   Crea/instala la Admin_Key y verifica el acceso
  mcp-key-setup ALIAS               Instala la MCP_Key con comando forzado y fija known_hosts
  discover-hosts [--network CIDR]   Busca hosts SSH (.local) y añade los elegidos
  host init [--force]               Crea hosts.yml inicial en el Private_Config_Dir
  list-tools                        Lista las herramientas MCP por servidor
  doctor                            Comprueba la configuración
  install-profile [--force]         Instala el perfil de steering en ~/.kiro/steering
  repo-setup [RUTA]                 Instala el hook pre-commit del Secret_Scanner
  scan-history [RUTA]               Busca secretos en el historial git

Nota RAG:
  RAG requiere Qdrant corriendo (docker compose --profile optional up qdrant)
  y el modelo de embeddings nomic-embed-text (ollama pull nomic-embed-text).
  Usa --ingest <directorio> para indexar documentos antes del chat."""

    parser = argparse.ArgumentParser(
        prog="myagent",
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-m",
        "--model",
        metavar="MODELO",
        default=None,
        help='Alias de modelo ("gpt-oss", "qwen", "deepseek", "glm", "glm-flash") o nombre completo de Ollama.',
    )
    parser.add_argument(
        "--rag",
        action=argparse.BooleanOptionalAction,
        default=os.getenv("MYAGENT_RAG", "0") == "1",
        help="Activa la herramienta rag_search (requiere Qdrant). Por defecto, según MYAGENT_RAG; --no-rag la desactiva.",
    )
    parser.add_argument(
        "--ingest",
        metavar="DIRECTORIO",
        default=None,
        help="Indexa el directorio en Qdrant antes de iniciar el chat.",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        default=False,
        help="Muestra los modelos disponibles y sale.",
    )
    parser.add_argument(
        "--unsafe",
        action="store_true",
        default=False,
        help=(
            "Desactiva el modo seguro (por defecto activo: pide confirmación [s/N] "
            "antes de cada bash_exec). Los comandos destructivos siempre piden confirmación."
        ),
    )
    parser.add_argument(
        "--safe",
        action="store_true",
        default=False,
        help="Alias obsoleto sin efecto: el modo seguro ya es el predeterminado.",
    )

    sub = parser.add_subparsers(dest="command", metavar="SUBCOMANDO")

    p = sub.add_parser("ssh-setup", help="Configura la Admin_Key SSH en los Pi_Host.")
    p.add_argument("aliases", nargs="*", metavar="ALIAS", help="Alias del inventario (por defecto, todos).")
    p.add_argument("--harden", action="store_true", help="Desactiva la autenticación por contraseña tras verificar la clave.")

    p = sub.add_parser("mcp-key-setup", help="Instala la MCP_Key con comando forzado en un Pi_Host.")
    p.add_argument("alias", metavar="ALIAS", help="Alias del servidor MCP (hosts.yml y mcp_servers.yml).")

    p = sub.add_parser("discover-hosts", help="Descubre hosts SSH (.local) y añade los seleccionados.")
    p.add_argument("--network", metavar="CIDR", default=None, help="Red a escanear (por defecto, la /24 local).")

    p = sub.add_parser("host", help="Gestión del inventario de hosts.")
    host_sub = p.add_subparsers(dest="host_command", metavar="ACCION", required=True)
    hp = host_sub.add_parser("init", help="Crea hosts.yml inicial desde hosts.example.yml.")
    hp.add_argument("--force", action="store_true", help="Sobrescribe un hosts.yml existente.")

    sub.add_parser("list-tools", help="Lista las herramientas MCP expuestas, por servidor.")
    sub.add_parser("doctor", help="Comprueba la configuración y muestra el comando de arreglo.")

    p = sub.add_parser("install-profile", help="Instala el perfil de steering en ~/.kiro/steering.")
    p.add_argument("--force", action="store_true", help="Sobrescribe sin preguntar.")

    p = sub.add_parser("repo-setup", help="Instala el hook pre-commit del Secret_Scanner.")
    p.add_argument("path", nargs="?", default=".", metavar="RUTA", help="Raíz del repositorio (por defecto, el directorio actual).")

    p = sub.add_parser("scan-history", help="Busca secretos en todo el historial git.")
    p.add_argument("path", nargs="?", default=".", metavar="RUTA", help="Raíz del repositorio (por defecto, el directorio actual).")

    p = sub.add_parser("rag", help="Carpetas indexadas por el RAG y sincronización con Qdrant.")
    rag_sub = p.add_subparsers(dest="rag_command", metavar="ACCION", required=True)
    rp = rag_sub.add_parser("add", help="Añade una carpeta a las fuentes (se indexa en el próximo sync).")
    rp.add_argument("path", metavar="CARPETA")
    rp = rag_sub.add_parser("remove", help="Quita una carpeta (sus fragmentos se borran en el próximo sync).")
    rp.add_argument("path", metavar="CARPETA")
    rag_sub.add_parser("list", help="Muestra las carpetas indexadas y el estado del índice.")
    rag_sub.add_parser("sync", help="Indexa lo nuevo o modificado y borra lo eliminado, sin abrir el chat.")
    return parser


# ----------------------------------------------------------------- subcomandos
# Los handlers solo llaman a las funciones de agent.homelab.*; los ejecuta el
# usuario. Devuelven el código de salida del proceso.

def _load_inventory():
    """Carga el inventario o imprime el error y devuelve None."""
    from agent.homelab.errors import InventoryFileMissingError
    from agent.homelab.inventory import HostInventory

    try:
        return HostInventory.load()
    except InventoryFileMissingError as exc:
        console.print(str(exc), style="red", markup=False, highlight=False)
    except (ValueError, OSError) as exc:
        console.print(f"Inventario no válido: {exc}", style="red", markup=False)
    return None


def _cmd_ssh_setup(args: argparse.Namespace) -> int:
    from agent.homelab import safety
    from agent.homelab.errors import HostNotFoundError
    from agent.homelab.ssh_provision import SSHProvisioner

    inventory = _load_inventory()
    if inventory is None:
        return 1
    try:
        hosts = [inventory.get(a) for a in args.aliases] if args.aliases else inventory.hosts()
    except HostNotFoundError as exc:
        console.print(str(exc), style="red", markup=False, highlight=False)
        return 1
    prov = SSHProvisioner(confirm=safety.confirm)
    failed = 0
    for host in hosts:
        if not prov.setup_host(host):
            failed += 1
            continue
        if args.harden:
            res = prov.harden_password_auth(host)
            console.print(res.message, markup=False)
            if not res.ok:
                failed += 1
    return 1 if failed else 0


def _cmd_mcp_key_setup(args: argparse.Namespace) -> int:
    from agent.homelab import mcp_client, safety
    from agent.homelab.errors import HostNotFoundError
    from agent.homelab.ssh_provision import SSHProvisioner

    inventory = _load_inventory()
    if inventory is None:
        return 1
    try:
        host = inventory.get(args.alias)
    except HostNotFoundError as exc:
        console.print(str(exc), style="red", markup=False, highlight=False)
        return 1
    entries = {e.alias: e for e in mcp_client.load_settings()}
    entry = entries.get(args.alias)
    if entry is None:
        console.print(
            f"No hay entrada '{args.alias}' en {mcp_client.default_settings_path()}.",
            markup=False,
        )
        return 1
    prov = SSHProvisioner(confirm=safety.confirm)
    try:
        res = prov.setup_mcp(host, entry)
    except (RuntimeError, OSError) as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    console.print(res.message, markup=False)
    return 0 if res.ok else 1


def _cmd_discover_hosts(args: argparse.Namespace) -> int:
    from agent.homelab import discovery

    inventory = _load_inventory()
    if inventory is None:
        return 1
    try:
        found = discovery.scan_ssh_hosts(args.network)
    except ValueError as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    selected = discovery.select_hosts(found)
    if not selected:
        return 0
    ssh_user = ""
    while not ssh_user:
        try:
            ssh_user = input("Usuario SSH para los hosts seleccionados: ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("Cancelado.", markup=False)
            return 1
    try:
        added = discovery.add_selected_to_inventory(inventory, selected, ssh_user)
    except ValueError as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    console.print(f"Añadidos {len(added)} host(s): {', '.join(h.alias for h in added) or '-'}", markup=False)
    return 0


def _cmd_host_init(args: argparse.Namespace) -> int:
    from agent.homelab import inventory

    try:
        path = inventory.init_inventory(force=args.force)
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    console.print(f"Inventario creado en {path}. Edítalo con tus valores reales.", markup=False)
    return 0


def _mcp_unavailable_text(alias: str, reason: str) -> str:
    text = f"Aviso: el servidor MCP '{alias}' no está disponible; se continúa sin sus herramientas"
    return f"{text}: {reason}" if reason else f"{text}."


def _connect_quietly(manager):
    """connect_all without the library's own warning (main prints one line itself)."""
    import logging

    log = logging.getLogger("agent.homelab.mcp_client")
    old = log.level
    if not log.isEnabledFor(logging.DEBUG):
        log.setLevel(logging.ERROR)
    try:
        return manager.connect_all()
    finally:
        log.setLevel(old)


def _cmd_list_tools(args: argparse.Namespace) -> int:
    from agent.homelab.mcp_client import MCPClientManager

    try:
        manager = MCPClientManager()
    except (ValueError, OSError) as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    try:
        _connect_quietly(manager)
        for alias, reason in getattr(manager, "failures", {}).items():
            console.print(
                _mcp_unavailable_text(alias, reason), style="yellow", markup=False, soft_wrap=True
            )
        grouped = manager.list_tools()
    finally:
        manager.close()
    if not grouped:
        console.print("No hay herramientas MCP disponibles.", markup=False)
        return 0
    for alias in sorted(grouped):
        console.print(f"[bold cyan]{alias}[/bold cyan]")
        for spec in grouped[alias]:
            console.print(f"  {spec.name}", markup=False, highlight=False)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    from agent.homelab import doctor

    results = doctor.run_checks()
    console.print(doctor.format_report(results), markup=False, highlight=False)
    return 0 if all(r.passed for r in results) else 1


def _cmd_install_profile(args: argparse.Namespace) -> int:
    from agent.homelab import safety, steering

    path = steering.install_steering_profile(force=args.force, confirm_fn=safety.confirm)
    console.print(f"Perfil de steering: {path}", markup=False)
    return 0


def _cmd_repo_setup(args: argparse.Namespace) -> int:
    from pathlib import Path

    from agent.homelab import git_secrets

    root = Path(args.path).resolve()
    if not (root / ".git").exists():
        console.print(f"{root} no es la raíz de un repositorio git.", markup=False)
        return 1
    git_secrets.install_pre_commit_hook(root)
    console.print(f"Hook pre-commit instalado en {root / '.git' / 'hooks' / 'pre-commit'}", markup=False)
    return 0


def _cmd_scan_history(args: argparse.Namespace) -> int:
    from pathlib import Path

    from agent.homelab import git_secrets

    try:
        findings = git_secrets.scan_history(Path(args.path).resolve())
    except RuntimeError as exc:
        console.print(f"Error: {exc}", markup=False)
        return 1
    for f in findings:
        console.print(f"{f.file_path}:{f.line_number}: {f.pattern_name}", markup=False, highlight=False)
    console.print(f"{len(findings)} posible(s) secreto(s) en el historial.", markup=False)
    return 1 if findings else 0


def _cmd_rag_add(args: argparse.Namespace) -> int:
    from agent.rag import sources

    try:
        root, added = sources.add_source(args.path)
    except NotADirectoryError as exc:
        console.print(str(exc), style="red", markup=False, soft_wrap=True)
        return 1
    msg = "Añadida" if added else "Ya estaba"
    console.print(f"{msg}: {root}. Se indexa con `myagent rag sync`.", markup=False, soft_wrap=True, highlight=False)
    return 0


def _cmd_rag_remove(args: argparse.Namespace) -> int:
    from agent.rag import sources

    root, removed = sources.remove_source(args.path)
    if not removed:
        console.print(f"No estaba en las fuentes: {root}", markup=False, soft_wrap=True, highlight=False)
        return 1
    console.print(f"Quitada: {root}. Sus fragmentos se borran en el próximo `myagent rag sync`.", markup=False, soft_wrap=True, highlight=False)
    return 0


def _cmd_rag_list(args: argparse.Namespace) -> int:
    from agent.rag import sources
    from agent.rag.extract import SUPPORTED_EXTS

    cfg = sources.load_sources()
    console.print(f"Fuentes ({sources.sources_path()}):", markup=False, soft_wrap=True, highlight=False)
    for s in cfg.sources or []:
        console.print(f"  {s}", markup=False, soft_wrap=True, highlight=False)
    if not cfg.sources:
        console.print("  (ninguna; añade una con `myagent rag add CARPETA`)", markup=False, soft_wrap=True)
    console.print("Formatos: " + " ".join(sorted(SUPPORTED_EXTS)), markup=False, soft_wrap=True, highlight=False)
    console.print(f"Límites por fichero: {cfg.max_file_mb} MB, {cfg.max_text_chars} caracteres de texto", markup=False, soft_wrap=True)
    try:
        from agent.rag.qdrant_rag import QdrantBackend

        st = QdrantBackend().stats()
    except Exception as exc:
        console.print(f"Índice: Qdrant no disponible ({exc})", markup=False, soft_wrap=True, highlight=False)
        return 0
    detail = ", ".join(f"{k}={v}" for k, v in sorted(st["by_status"].items())) or "vacío"
    console.print(f"Índice: {st['files']} ficheros ({detail}), {st['points']} fragmentos", markup=False, soft_wrap=True, highlight=False)
    return 0


def _cmd_rag_sync(args: argparse.Namespace) -> int:
    import logging

    from agent.rag.qdrant_rag import QdrantBackend

    import urllib.request

    from agent.config import OLLAMA_HOST

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        urllib.request.urlopen(f"{OLLAMA_HOST}/api/version", timeout=5).read()
    except OSError:
        console.print(f"Ollama no responde en {OLLAMA_HOST}: hace falta para los embeddings.", style="red", markup=False, soft_wrap=True)
        return 1
    import signal
    import sys

    # systemctl stop envía SIGTERM: se sale limpiamente y se guarda el progreso.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        stats = QdrantBackend().sync_sources()
    except Exception as exc:
        console.print(f"Error en la sincronización: {exc}", style="red", markup=False, soft_wrap=True, highlight=False)
        return 1
    console.print(f"RAG sincronizado: {stats.summary()}", markup=False, soft_wrap=True, highlight=False)
    return 0


HANDLERS = {
    "rag add": _cmd_rag_add,
    "rag remove": _cmd_rag_remove,
    "rag list": _cmd_rag_list,
    "rag sync": _cmd_rag_sync,
    "ssh-setup": _cmd_ssh_setup,
    "mcp-key-setup": _cmd_mcp_key_setup,
    "discover-hosts": _cmd_discover_hosts,
    "host init": _cmd_host_init,
    "list-tools": _cmd_list_tools,
    "doctor": _cmd_doctor,
    "install-profile": _cmd_install_profile,
    "repo-setup": _cmd_repo_setup,
    "scan-history": _cmd_scan_history,
}


def _dispatch(args: argparse.Namespace) -> int:
    """Ejecuta el handler del subcomando indicado y devuelve su código de salida."""
    key = args.command
    if key == "host":
        key = f"host {args.host_command}"
    elif key == "rag":
        key = f"rag {args.rag_command}"
    return int(HANDLERS[key](args) or 0)


def _silence_reasoning_warning() -> None:
    """Oculta solo el aviso "reasoningContent is not supported by Ollama".

    gpt-oss devuelve su razonamiento en un bloque aparte; el conector de Ollama de
    Strands no lo reenvía en los turnos siguientes y avisa cada vez. Es inofensivo
    (se conservan preguntas, respuestas y resultados de herramientas).
    """
    import logging

    class _Filter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            return "reasoningContent is not supported by Ollama" not in record.getMessage()

    logging.getLogger("strands.models.ollama").addFilter(_Filter())


def _start_warmup(agent, model_id: str):
    """Procesa en segundo plano el prompt del sistema y las herramientas.

    Ollama guarda en caché el comienzo del último prompt. Al enviar al arrancar el
    mismo prompt del sistema y las mismas herramientas que la primera pregunta
    (pidiendo un solo token), esa primera pregunta solo tiene que procesar el
    mensaje del usuario. Si el usuario pregunta antes de que termine, Ollama la
    pone en cola y reutiliza igualmente lo ya procesado.
    Se desactiva con MYAGENT_WARMUP=0.
    """
    import asyncio
    import os
    import threading

    if os.getenv("MYAGENT_WARMUP", "1") == "0":
        return None
    from strands.models.ollama import OllamaModel

    warm_model = OllamaModel(host=OLLAMA_HOST, model_id=model_id, max_tokens=1)
    tool_specs = agent.tool_registry.get_all_tool_specs()
    system_prompt = agent.system_prompt

    async def _run():
        stream = warm_model.stream([{"role": "user", "content": [{"text": "."}]}], tool_specs, system_prompt)
        async for _ in stream:
            pass

    def _worker():
        try:
            asyncio.run(_run())
        except Exception:  # noqa: BLE001 - el precalentamiento nunca debe romper el chat
            pass

    t = threading.Thread(target=_worker, name="myagent-warmup", daemon=True)
    t.start()
    return t


def _make_gated_bash_exec():
    """bash_exec con confirmación vía safety.gate (modo seguro o comando destructivo)."""
    from strands import tool as strands_tool

    from agent.homelab import safety
    from agent.tools import bash_exec as real_bash_exec

    @strands_tool
    def bash_exec(command: str) -> str:
        """Ejecuta un comando de shell (con confirmación previa en modo seguro).

        Args:
            command: Comando a ejecutar.

        Returns:
            Stdout y stderr combinados (máx. 4000 caracteres).
        """
        rejection = safety.gate("local", command)
        if rejection is not None:
            return rejection
        return real_bash_exec(command)

    return bash_exec


def _make_gated_file_write():
    """file_write con confirmación siempre: es una acción de escritura."""
    from strands import tool as strands_tool

    from agent.homelab import safety
    from agent.tools import file_write as real_file_write

    @strands_tool
    def file_write(path: str, content: str) -> str:
        """Escribe o sobreescribe el contenido completo de un fichero (pide confirmación siempre).

        Crea el fichero y los directorios padre si no existen. Úsalo solo cuando el
        usuario haya pedido explícitamente crear o modificar un fichero.

        Args:
            path: Ruta al fichero (absoluta o relativa al directorio actual).
            content: Contenido completo a escribir en el fichero.

        Returns:
            Mensaje de confirmación con ruta absoluta y número de caracteres escritos.
        """
        import os

        preview = content if len(content) <= 400 else content[:400] + f"\n… ({len(content)} caracteres)"
        shown = f"escribir {os.path.abspath(os.path.expanduser(path))}\n{preview}"
        rejection = safety.gate("local", shown, read_only=False, safe_mode=True)
        if rejection is not None:
            return rejection
        return real_file_write(path, content)

    return file_write


# ------------------------------------------------------------ homelab en el chat
def _notes_path():
    """Ruta local de las Homelab_Notes (variable de entorno o `notes_path` en el
    Private_Config_Dir). Devuelve None si no está configurada o no es un directorio."""
    import os
    from pathlib import Path

    raw = os.environ.get(NOTES_ENV_VAR, "").strip()
    if not raw:
        try:
            from agent.homelab.private_config import private_config_dir

            cfg = private_config_dir() / NOTES_CONFIG_FILENAME
            raw = cfg.read_text(encoding="utf-8").strip() if cfg.is_file() else ""
        except (ValueError, OSError):
            raw = ""
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_dir() else None


def _system_prompt(notes_path=None) -> str:
    if notes_path is None:
        return SYSTEM_PROMPT
    return (
        SYSTEM_PROMPT
        + f"\n- Las notas del homelab están montadas localmente en {notes_path}; "
        "léelas con file_read/list_dir (y rag_search si está activo) antes de responder "
        "sobre detalles privados."
    )


def _homelab_tools() -> list:
    """Herramientas remotas si el inventario carga; sin inventario imprime el
    mensaje (ruta esperada y `myagent host init`) y sigue sin ellas."""
    if _load_inventory() is None:
        return []
    from agent.homelab.deploy import deploy_plan, deploy_smoke_check
    from agent.homelab.remote_tools import remote_exec, remote_file_transfer

    return [remote_exec, remote_file_transfer, deploy_plan, deploy_smoke_check]


def _mcp_tools():
    """Conecta los servidores MCP; avisa por cada servidor inalcanzable.
    Devuelve (herramientas, manager o None)."""
    from agent.homelab import safety
    from agent.homelab.mcp_client import MCPClientManager
    from agent.homelab.mcp_tools import build_mcp_tools

    try:
        manager = MCPClientManager()
    except (ValueError, OSError) as exc:
        console.print(f"Aviso: configuración MCP no válida: {exc}", style="yellow", markup=False)
        return [], None
    if not manager._entries:
        return [], None
    try:
        connected = _connect_quietly(manager)
        for alias in manager._entries:
            if alias not in connected:
                console.print(
                    _mcp_unavailable_text(alias, getattr(manager, "failures", {}).get(alias, "")),
                    style="yellow",
                    markup=False,
                    soft_wrap=True,
                )
        return build_mcp_tools(manager, safety.confirm), manager
    except Exception as exc:  # noqa: BLE001 - MCP nunca debe impedir el chat
        console.print(f"Aviso: error al iniciar MCP: {exc}", style="yellow", markup=False)
        manager.close()
        return [], None


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command:
        sys.exit(_dispatch(args))

    if args.list_models:
        _print_models()
        sys.exit(0)

    # Importaciones diferidas para agilizar --list-models y arranques rápidos
    from strands import Agent
    from strands.models.ollama import OllamaModel

    from agent.tools import bash_exec, file_read, file_write, list_dir

    model_id = _resolve_model(args.model)

    # --ingest: indexar documentos antes del chat
    if args.ingest:
        from agent.rag.qdrant_rag import QdrantBackend

        from pathlib import Path

        from agent.rag import sources

        target = Path(args.ingest).expanduser()
        if target.is_dir():
            # Así el sync diario la mantiene al día.
            root, added = sources.add_source(target)
            if added:
                console.print(f"Carpeta añadida a las fuentes del RAG: {root}", markup=False, highlight=False)
        console.print(f"[bold yellow]Indexando documentos en:[/bold yellow] {args.ingest}")
        with console.status("[bold green]Indexando…[/bold green]"):
            backend = QdrantBackend()
            count = backend.ingest(args.ingest)
        console.print(f"[bold green]✓[/bold green] Indexados {count} documento(s).")
        # --ingest implica --rag para el chat posterior
        args.rag = True

    # Herramientas disponibles
    tools: list = [bash_exec, file_read, _make_gated_file_write(), list_dir]

    # Modo seguro por defecto; --unsafe es la única forma de desactivarlo.
    from agent.homelab import safety

    safety.set_safe_mode(not args.unsafe)
    tools[0] = _make_gated_bash_exec()

    if args.rag:
        from agent.tools import rag_search
        tools.append(rag_search)

    # Homelab: herramientas remotas (solo con inventario) y MCP
    tools.extend(_homelab_tools())
    mcp_tools, mcp_manager = _mcp_tools()
    tools.extend(mcp_tools)

    # Homelab_Notes: file_read/list_dir ya leen cualquier ruta local; con --rag
    # se indexa además la ruta para que rag_search la cubra (incremental).
    notes = _notes_path()
    if notes is not None and args.rag:
        try:
            from agent.rag.qdrant_rag import QdrantBackend

            QdrantBackend().ingest(str(notes))
        except Exception as exc:  # noqa: BLE001
            console.print(f"Aviso: no se pudieron indexar las notas: {exc}", style="yellow", markup=False)

    ollama_model = OllamaModel(
        host=OLLAMA_HOST,
        model_id=model_id,
        temperature=0.7,
    )

    agent = Agent(
        model=ollama_model,
        system_prompt=_system_prompt(notes),
        tools=tools,
    )

    console.print(
        f"[bold cyan]myagent[/bold cyan] — modelo: [green]{model_id}[/green]"
        + (" | [yellow]RAG activo[/yellow]" if args.rag else "")
    )
    _silence_reasoning_warning()
    _start_warmup(agent, model_id)
    console.print("[dim]Escribe tu mensaje. 'exit' o 'quit' para salir.[/dim]\n")

    while True:
        try:
            user_input = console.input("[bold blue]Tú:[/bold blue] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Hasta luego.[/dim]")
            break

        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit", "salir"}:
            console.print("[dim]Hasta luego.[/dim]")
            break

        # Sin spinner (Live): ocultaba el prompt de confirmación de --safe.
        console.print("[dim]Pensando…[/dim]")
        response = agent(user_input)

        console.print(f"\n[bold green]Agente:[/bold green] {response}\n")
    if mcp_manager is not None:
        mcp_manager.close()


if __name__ == "__main__":
    main()
