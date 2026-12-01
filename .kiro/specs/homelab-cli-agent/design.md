# Design Document

## Overview

The Homelab CLI Agent extends the existing `myagent-local` Python CLI (Strands Agents SDK + Ollama, `agent/main.py`, `agent/tools.py`, `agent/config.py`, `agent/rag/`) with homelab operations: a private host inventory, key-based SSH provisioning with two separate SSH identities, transparent remote command execution on Raspberry Pis, an MCP client that reaches the `familia-mcp` server over SSH STDIO through a forced-command restricted key, safety confirmation and audit logging, git secret scanning, and setup/diagnostic tooling (`doctor`, profile install).

The design keeps the existing architecture intact: a `strands.Agent` driven by an `OllamaModel`, with capabilities added as additional `@tool`-decorated functions and additional CLI subcommands in `agent/main.py`. No new agent framework, model runtime, or RAG backend is introduced. All new private state is confined to one directory outside git (`Private_Config_Dir`), consistent with the existing `.env`/`.env.example` convention already used for `OLLAMA_HOST`, `QDRANT_URL`, etc.

Key technical decisions:

- **MCP transport**: use the Strands SDK's native `MCPClient` (package `strands`, module `strands.tools.mcp`) with the MCP Python SDK's `stdio_client`, pointed at an `ssh` subprocess as the child process command. This is the same mechanism the SDK already documents for local STDIO MCP servers — the only difference is that the "local command" is `ssh -i <mcp_key> ... user@host` rather than a local binary. No custom MCP protocol code is written. Source: [Strands — Connect your agent to MCP tools](https://strandsagents.com/docs/user-guide/sdk/tools/mcp-tools/).
- **SSH as a two-identity trust boundary**: the design relies on OpenSSH's own `authorized_keys` `restrict,command="..."` mechanism (not a custom sandbox) to make the MCP_Key unable to open a shell. This is standard OpenSSH forced-command syntax and requires no new protocol work.
- **Everything private lives under one directory** (`Private_Config_Dir`, default `~/.config/myagent-homelab`), loaded via `python-dotenv` + `PyYAML`, following the same pattern `agent/config.py` already uses for `.env`.
- **Secret scanning** is implemented as a small, dependency-free Python pre-commit hook (regex-based) rather than pulling in a heavyweight third-party scanner, keeping the dependency footprint consistent with the project's minimal `requirements.txt`.

## Architecture

```mermaid
flowchart TB
    subgraph CLI["agent/main.py (CLI entry point)"]
        ARGP["argparse: existing flags + new subcommands\n(ssh-setup, mcp-key-setup, discover-hosts,\nlist-tools, doctor, install-profile, scan-history)"]
    end

    subgraph CoreTools["agent/tools.py (existing @tool functions)"]
        T1[bash_exec]
        T2[file_read / file_write / list_dir]
        T3[rag_search]
    end

    subgraph HomelabPkg["agent/homelab/ (new package)"]
        INV["inventory.py\nHost_Inventory loader/writer"]
        SSHPROV["ssh_provision.py\nSSH_Provisioner"]
        REMOTE["remote_tools.py\n@tool remote_exec, remote_file_transfer"]
        MCPCLI["mcp_client.py\nMCP_Client wrapper over Strands MCPClient"]
        SAFETY["safety.py\nConfirmation_Prompt, Destructive_Command detection,\nredaction, audit log writer"]
        DEPLOY["deploy.py\n@tool deploy_plan, deploy_step helpers"]
        DOCTOR["doctor.py\ndoctor command checks"]
        PRIVCFG["private_config.py\nPrivate_Config_Dir path + permission checks"]
    end

    subgraph Private["Private_Config_Dir (outside git)"]
        HOSTS[hosts.yml]
        ENVF[.env]
        MCPSET[mcp_servers.yml]
        SSHCFG[ssh_config fragment]
        AUDIT[audit.log]
        KNOWNHOSTS[known_hosts.<alias>]
    end

    subgraph PiHosts["Raspberry Pi hosts (SSH)"]
        MCPHOST["mcpserver.local\nfamilia-mcp (forced command)"]
        OTHERPI["pidata.local, nextcloudpi.local,\npimonitor.local, openvoice.local"]
    end

    ARGP --> INV
    ARGP --> SSHPROV
    ARGP --> DOCTOR
    ARGP --> MCPCLI

    CLI --> CoreTools
    CLI -->|tools list| REMOTE
    CLI -->|tools list| DEPLOY
    CLI -->|tools list, when configured| MCPCLI

    REMOTE --> INV
    REMOTE --> SAFETY
    REMOTE -->|ssh with Admin_Key| OTHERPI
    SSHPROV --> INV
    SSHPROV -->|installs Admin_Key / MCP_Key| OTHERPI
    SSHPROV -->|installs MCP_Key forced-command| MCPHOST
    MCPCLI -->|ssh with MCP_Key, STDIO| MCPHOST
    MCPCLI --> SAFETY
    DEPLOY --> REMOTE
    DEPLOY --> SAFETY

    INV --> HOSTS
    SSHPROV --> SSHCFG
    SSHPROV --> KNOWNHOSTS
    MCPCLI --> MCPSET
    SAFETY --> AUDIT
    PRIVCFG --> Private
```

### Process flow: remote command execution

```mermaid
sequenceDiagram
    actor User
    participant LLM as Ollama model
    participant Agent as strands.Agent
    participant RT as remote_exec tool
    participant Safety as safety.py
    participant SSH as ssh subprocess
    participant Pi as Pi_Host

    User->>Agent: "update pidata"
    Agent->>LLM: prompt + tool schema
    LLM->>Agent: tool_call remote_exec(alias="pidata", command="...")
    Agent->>RT: invoke
    RT->>Safety: resolve alias, classify command
    alt Destructive_Command or safe mode
        Safety->>User: Confirmation_Prompt (target + full command)
        User-->>Safety: approve / reject
    end
    alt approved
        RT->>SSH: ssh -i admin_key -o BatchMode=yes pidata "command"
        SSH->>Pi: execute
        Pi-->>SSH: stdout, stderr, exit code
        SSH-->>RT: result
        RT->>Safety: redact + append audit log
        RT-->>Agent: output, exit code
    else rejected
        RT-->>Agent: rejection message
    end
    Agent->>LLM: tool result
    LLM->>User: response
```

### Process flow: MCP tool call with parked action

```mermaid
sequenceDiagram
    actor User
    participant Agent as strands.Agent
    participant MCPC as MCP_Client (Strands MCPClient)
    participant SSH as ssh subprocess (MCP_Key, forced command)
    participant Server as familia-mcp

    Note over MCPC,SSH: Startup: MCPC connects once per configured server
    MCPC->>SSH: ssh -i mcp_key -o BatchMode=yes<br/>-o StrictHostKeyChecking=yes<br/>-o UserKnownHostsFile=pinned<br/>-o ServerAliveInterval=30 -F none mcpserver
    SSH->>Server: forced command starts familia-mcp, STDIO
    Server-->>MCPC: tool list (Internal_Confirm_Tool entries filtered out)

    Agent->>MCPC: call ha_set_something(args)
    MCPC->>Server: forward call (<=20s timeout)
    Server-->>MCPC: result reports Parked_Action
    MCPC-->>Agent: result
    Agent->>User: display parked action, ask to confirm
    User->>Agent: confirm
    Agent->>MCPC: call ha_confirm_action(action_id)
    MCPC->>Server: forward confirm call
    Server-->>MCPC: final result
    MCPC-->>Agent: result
```

## Components and Interfaces

All new code lives in a new `agent/homelab/` package alongside the existing `agent/` package, keeping `agent/tools.py`, `agent/config.py`, and `agent/main.py` additive rather than rewritten. `agent/main.py` gains new `argparse` subcommands but keeps the existing default "chat" behavior when no subcommand is given, matching current usage (`myagent`, `myagent -m deepseek --rag`, etc.).

### `agent/homelab/private_config.py` — Private_Config_Dir access

```python
def private_config_dir() -> Path:
    """Returns Private_Config_Dir, from MYAGENT_HOMELAB_DIR env var or
    default ~/.config/myagent-homelab. Does not create it."""

def ensure_private_config_dir() -> Path:
    """Creates Private_Config_Dir with mode 700 if absent. Returns path."""

def check_permissions() -> list[PermissionFinding]:
    """Used by doctor: dir must be 700, each file in it 600."""
```

### `agent/homelab/inventory.py` — Host_Inventory (Requirement 2)

```python
@dataclass(frozen=True)
class PiHost:
    alias: str
    hostname: str          # "<alias>.local" pattern, validated
    ssh_user: str
    role: str              # one of known Role_Tag values, extensible
    deployment_allowed: bool

class HostInventory:
    def load(path: Path | None = None) -> "HostInventory": ...
    def save(self) -> None: ...
    def get(self, alias: str) -> PiHost: ...               # raises HostNotFoundError
    def resolve_role(self, role: str) -> PiHost: ...        # raises AmbiguousRoleError / HostNotFoundError
    def aliases(self) -> list[str]: ...
    def add(self, host: PiHost) -> None: ...                # used by discovery
```

`hosts.yml` / `hosts.example.yml` schema (YAML list):

```yaml
- alias: mcpserver
  hostname: mcpserver.local
  ssh_user: pi
  role: mcp
  deployment_allowed: true
- alias: pidata
  hostname: pidata.local
  ssh_user: pi
  role: backup-data
  deployment_allowed: false
```

`HostInventory.load` raises `InventoryFileMissingError` (message names the expected path and the `myagent host init` command) when the file is absent — satisfies Requirement 2.6.

### `agent/homelab/discovery.py` — network scan (Requirement 2.4-2.5)

```python
def scan_ssh_hosts(network_cidr: str | None = None, timeout: float = 0.5) -> list[DiscoveredHost]:
    """Scans the local network for hosts answering on TCP/22.
    Uses the host's own ARP/mDNS-resolvable addresses; no new dependency
    beyond the standard library socket module. Returns hostname (if
    resolvable via .local/mDNS) and IP (IP never written to disk or logs)."""
```

Discovered hosts are only ever added to the inventory (as `.local` alias/hostname) after explicit user selection — raw IPs are not persisted, satisfying Requirement 7 privacy rules.

### `agent/homelab/ssh_provision.py` — SSH_Provisioner (Requirement 3)

```python
class SSHProvisioner:
    def ensure_admin_key(self) -> Path: ...
        # ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_myagent_admin -N <passphrase>, chmod 600

    def ensure_mcp_key(self) -> Path: ...
        # separate file, e.g. ~/.ssh/id_ed25519_myagent_mcp

    def install_admin_key(self, host: PiHost, password: str) -> InstallResult: ...
        # ssh-copy-id equivalent using sshpass-free interactive password prompt
        # (paramiko or subprocess + pexpect-free approach: use `ssh-copy-id`
        # binary via subprocess, which already handles idempotent append)

    def install_mcp_key_forced_command(self, mcp_command: str) -> InstallResult: ...
        # appends: restrict,command="<mcp_command>" ssh-ed25519 AAAA... to the
        # MCP host's authorized_keys, idempotently (checks for existing entry
        # with same key material before appending)

    def write_ssh_config_entry(self, host: PiHost, key_path: Path) -> None: ...
        # idempotent Host block manager in ~/.ssh/config, delimited by
        # "# myagent:<alias> start/end" markers so re-runs replace cleanly

    def verify_access(self, host: PiHost) -> bool: ...
        # ssh -o BatchMode=yes -o PasswordAuthentication=no host true

    def harden_password_auth(self, host: PiHost) -> None: ...
        # requires prior verify_access success + Confirmation_Prompt

    def pin_known_hosts(self, host: PiHost, known_hosts_path: Path) -> str: ...
        # ssh-keyscan, displays fingerprint, writes only after user confirms
```

`install_admin_key` and `write_ssh_config_entry` are idempotent by construction (checked-before-write), satisfying Requirement 3.6. `SSHProvisioner` never logs or stores the one-time password parameter (Requirement 3.7) — it is held in a local variable passed directly to the subprocess's stdin and not included in any return value, exception message, or audit log call.

### `agent/homelab/remote_tools.py` — Remote_Exec_Tool and transfer (Requirement 4)

```python
@tool
def remote_exec(alias: str, command: str) -> str:
    """Runs a shell command on a Pi_Host over SSH with the Admin_Key.
    Displays "<alias>: <command>" before executing. Enforces 15s connect
    timeout, 120s run timeout. Returns combined output + exit code, or an
    error naming known aliases if alias is unknown."""

@tool
def remote_file_transfer(alias: str, local_path: str, remote_path: str, direction: str) -> str:
    """direction: "upload" | "download". Uses scp with the Admin_Key."""
```

Both route through `safety.py` for Confirmation_Prompt / audit logging before and after the underlying `subprocess.run(["ssh", "-i", admin_key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ...])` call. This mirrors the existing `bash_exec` implementation style in `agent/tools.py` (subprocess + timeout + truncation) rather than introducing a new remote-execution library.

### `agent/homelab/mcp_client.py` — MCP_Client (Requirement 5)

```python
@dataclass(frozen=True)
class MCPServerEntry:
    alias: str
    command_template: str     # e.g. "ssh -F none -o BatchMode=yes ... {user}@{host} familia-mcp"
    mcp_key_path: Path
    known_hosts_path: Path
    ssh_user: str
    timeout_seconds: int = 20

class MCPClientManager:
    def load_settings(path: Path | None = None) -> list[MCPServerEntry]: ...
    def connect_all(self) -> dict[str, "ConnectedServer"]: ...
        # for each entry: build strands.tools.mcp.MCPClient(
        #     lambda: stdio_client(StdioServerParameters(
        #         command="ssh", args=[... -i mcp_key_path, "-o", "BatchMode=yes",
        #                               "-o", f"UserKnownHostsFile={known_hosts_path}",
        #                               "-o", "StrictHostKeyChecking=yes",
        #                               "-o", "ServerAliveInterval=30", "-F", "none",
        #                               f"{ssh_user}@{host}", ...])))
        # on connection or host-key failure: log warning naming alias, continue
        # without that server's tools (Req 5.15)

    def list_tools(self) -> dict[str, list[ToolSpec]]: ...
        # grouped by server alias; excludes any tool whose name ends in
        # "_confirm_action" from what's exposed to the LLM (Req 5.6)

    def call_tool(self, server_alias: str, tool_name: str, args: dict) -> ToolResult: ...
        # rejects if tool_name not in that server's listed tools (Req 5.7)
        # applies per-call timeout from entry.timeout_seconds (Req 5.9, 5.10)

    def confirm_parked_action(self, server_alias: str, confirm_tool_name: str, action_id: str) -> ToolResult: ...
        # the ONLY code path allowed to call an Internal_Confirm_Tool;
        # invoked solely from the terminal confirmation flow, never from a
        # tool-call dispatched on behalf of the LLM (Req 5.14)
```

`mcp_servers.yml` / `mcp_servers.example.yml` schema:

```yaml
- alias: familia
  ssh_user: mcp
  hostname: mcpserver.local
  mcp_key_path: ~/.ssh/id_ed25519_myagent_mcp
  known_hosts_path: ~/.config/myagent-homelab/known_hosts.mcpserver
  command: familia-mcp
  timeout_seconds: 20
```

The wrapper around each MCP tool (exposed to the `strands.Agent` as regular `@tool` callables, same shape as `rag_search`) is what performs the Internal_Confirm_Tool filtering and the Parked_Action detection — the LLM only ever sees ordinary MCP tools.

### `agent/homelab/safety.py` — Safety and Auditing (Requirement 6)

```python
DESTRUCTIVE_PATTERNS: list[re.Pattern]  # rm -rf, mkfs, dd, shutdown, reboot,
                                          # iptables/ufw/firewall-cmd, useradd/userdel,
                                          # passwd, sshd_config edits, parted/fdisk, etc.

def is_destructive(command: str) -> bool: ...

def confirm(prompt_text: str) -> bool: ...
    # rich console.input, returns True only on explicit affirmative

def redact(text: str) -> str: ...
    # regex-redacts password=..., token=..., Bearer ..., AKIA..., -----BEGIN...
    # before the text reaches the LLM or the audit log

def append_audit_log(target: str, command: str, exit_code: int) -> None: ...
    # appends "<iso8601>\t<target>\t<command>\t<exit_code>\n" to
    # Private_Config_Dir/audit.log; command/output text is pre-redacted
    # by the caller before being included
```

Safe mode (default True) gates `remote_exec`, `bash_exec`, `file_write`, and MCP tool forwarding behind `confirm()`; this reuses the existing `--safe` wrapper pattern already present in `agent/main.py` (the `bash_exec` safe-mode shim), generalized into `safety.py` so all four tool families share one implementation instead of four copies.

### `agent/homelab/deploy.py` — Deployment_Plan (Requirement 12)

```python
@dataclass(frozen=True)
class DeployStep:
    description: str
    command: str
    target_alias: str

@tool
def deploy_plan(alias: str, steps: list[dict]) -> str:
    """Displays the full Deployment_Plan (all steps) and waits for one
    user approval before the first step runs; then executes steps via
    remote_exec, stopping and reporting on first failure."""

@tool
def deploy_smoke_check(alias: str, service_name: str) -> str:
    """Runs `systemctl is-active <service>` (and journalctl excerpt on
    failure) on the target and reports pass/fail."""
```

`deploy_plan` is a thin orchestrator over `remote_exec` + `safety.py`; it does not reimplement SSH handling.

### `agent/homelab/git_secrets.py` — Secret_Scanner (Requirement 7)

```python
SECRET_PATTERNS: dict[str, re.Pattern]  # aws_key, pem_header, password_assignment,
                                          # secret_key_assignment, ipv4, mac_address
ALLOWLIST_PATTERNS: list[re.Pattern]    # r"\b[\w.-]+\.local\b", plus user-provided allow-list

def scan_text(text: str, filename: str) -> list[Finding]: ...
def scan_staged_changes() -> list[Finding]: ...   # git diff --cached, per-file/line
def scan_history() -> list[Finding]: ...           # git log -p across full history
def install_pre_commit_hook(repo_root: Path) -> None: ...
```

Finding objects carry file path + line number only; the matched secret value itself is never included in any printed finding (Requirement 7.6). The pre-commit hook is a short shell script (`.git/hooks/pre-commit`) that calls `python -m agent.homelab.git_secrets scan-staged` and exits non-zero on any finding, installed by a `myagent repo-setup` subcommand.

### `agent/homelab/doctor.py` — diagnostics (Requirement 11, 8)

```python
@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    fix_command: str | None

def run_checks() -> list[CheckResult]: ...
    # Ollama reachable, Admin_Key present, MCP_Key present and != Admin_Key,
    # Host_Inventory loads and validates, each configured MCP server
    # reachable, Private_Config_Dir + file permissions, pre-commit hook
    # installed, Existing_Backup location reachable (if configured)

def backup_paths() -> list[Path]: ...
    # Private_Config_Dir, hosts.yml, mcp_servers.yml, .env, ssh config
    # fragment, audit log config — NOT including SSH private keys unless
    # the user opted in
```

### `agent/homelab/steering.py` — Global_Steering_File install (Requirement 9)

```python
def install_steering_profile(force: bool = False) -> Path: ...
    # creates ~/.kiro/steering/ if absent; writes homelab-profile.md with
    # frontmatter `inclusion: always`; refuses to overwrite unless force
    # or user confirms interactively
```

The generated file is a static Markdown template with placeholders filled from the `hosts.example.yml` Role_Tag list — it never reads the real Host_Inventory, so no real alias/hostname data can leak into the steering file (Requirement 9.7).

### `agent/main.py` changes

- New subcommands added as `argparse` sub-parsers alongside the existing flags: `ssh-setup`, `mcp-key-setup`, `discover-hosts`, `list-tools`, `doctor`, `install-profile`, `repo-setup`, `scan-history`. The existing no-subcommand chat behavior is preserved unchanged.
- `tools` list extended conditionally: `remote_exec` and `remote_file_transfer` are added whenever `Host_Inventory` loads successfully; MCP-backed tools are added per connected server from `MCPClientManager.connect_all()`; `deploy_plan`/`deploy_smoke_check` are added alongside `remote_exec`.
- `SYSTEM_PROMPT` gains the Requirement 10.1 statement about `Homelab_Notes` location and a short description of alias-based host addressing (Requirement 2.7-2.8), following the same Spanish-language, concise style as the existing prompt.
- Safe mode (`--safe`) becomes the default per Requirement 6.5; an `--unsafe` flag is added to disable it explicitly, replacing the current opt-in `--safe`.

## Data Models

```python
# agent/homelab/models.py

@dataclass(frozen=True)
class PiHost:
    alias: str
    hostname: str
    ssh_user: str
    role: str
    deployment_allowed: bool

@dataclass(frozen=True)
class MCPServerEntry:
    alias: str
    hostname: str
    ssh_user: str
    mcp_key_path: Path
    known_hosts_path: Path
    command: str
    timeout_seconds: int = 20

@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str
    exit_code: int | None = None
    is_parked_action: bool = False
    confirm_tool_name: str | None = None
    action_id: str | None = None

@dataclass(frozen=True)
class Finding:
    file_path: str
    line_number: int
    pattern_name: str

@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    fix_command: str | None

@dataclass(frozen=True)
class AuditRecord:
    timestamp: str      # ISO 8601
    target: str          # Pi_Host alias or "local"
    command: str          # pre-redacted
    exit_code: int | None
```

Persistence formats:

| Data | Format | Location |
|---|---|---|
| Host_Inventory | YAML list of `PiHost` | `Private_Config_Dir/hosts.yml` (real), `hosts.example.yml` (tracked) |
| MCP_Settings_File | YAML list of `MCPServerEntry` | `Private_Config_Dir/mcp_servers.yml` (real), `mcp_servers.example.yml` (tracked) |
| `.env` | dotenv key=value | `Private_Config_Dir/.env` and/or repo-root `.env` (real), `.env.example` (tracked) |
| Audit log | tab-separated append-only lines | `Private_Config_Dir/audit.log` |
| SSH config fragment | OpenSSH config block, marker-delimited | `~/.ssh/config` (managed block only) |
| Pinned known_hosts | OpenSSH known_hosts format | `Private_Config_Dir/known_hosts.<alias>` |

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system—essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

The acceptance criteria were analyzed through a prework pass classifying each as testable-as-property, testable-as-example, edge-case, or not testable (see prework analysis performed for this feature). Several candidate properties were then merged where one subsumed another (e.g. the four separate "confirm before X" criteria in Requirements 1, 5, and 6 collapse into one general safe-mode/destructive-command gating property; the "accept allow-listed values" and "reject secret patterns" criteria in Requirement 7 are combined into one two-sided scanner-classification property). The properties below are the result of that reflection.

### Property 1: Tool failures never raise, always return an error string

*For any* exception raised while executing a remote command, file transfer, or MCP tool call, the enclosing tool function SHALL catch it and return an error string to the caller rather than propagating the exception.

**Validates: Requirements 1.5**

### Property 2: Host_Inventory round-trips through save/load

*For any* list of valid `PiHost` records, saving them to the Host_Inventory file and loading it back SHALL produce an equal list of records, in the same order, with all fields (alias, hostname, ssh_user, role, deployment_allowed) preserved.

**Validates: Requirements 2.2**

### Property 3: Adding a discovered host grows the inventory and preserves existing entries

*For any* `HostInventory` and any `PiHost` not already present by alias, calling `add` SHALL result in an inventory whose alias set is exactly the original alias set plus the new alias, with every previously stored host's fields unchanged.

**Validates: Requirements 2.5**

### Property 4: Role resolution returns the unique match or signals ambiguity correctly

*For any* `HostInventory` and any Role_Tag value, `resolve_role` SHALL: return the single host with that role when exactly one host has it; raise an ambiguous-choice error listing exactly the aliases of all hosts with that role when more than one host has it; and raise a not-found error when no host has it.

**Validates: Requirements 2.8, 2.9**

### Property 5: Deployment is refused for hosts not allowed to deploy

*For any* `PiHost` with `deployment_allowed = False`, any attempt to run `deploy_plan` against that host's alias SHALL be refused, and the refusal message SHALL name the `deployment_allowed` flag, with no remote command executed.

**Validates: Requirements 2.10**

### Property 6: Writing an SSH config entry preserves every other entry

*For any* existing `~/.ssh/config` content (as a sequence of `Host` blocks, possibly including a prior managed block for the same alias) and any `PiHost`, calling `write_ssh_config_entry` SHALL preserve every `Host` block not belonging to that alias unchanged (same content, same relative order) and SHALL result in exactly one managed block for that alias.

**Validates: Requirements 3.3**

### Property 7: Key installation and config-entry writing are idempotent

*For any* `PiHost` and any key, calling the install operation (`install_admin_key` write-path, `write_ssh_config_entry`, or `install_mcp_key_forced_command`) twice in succession with the same arguments SHALL produce the same resulting file content as calling it once (no duplicate `authorized_keys` lines, no duplicate `Host`/managed blocks).

**Validates: Requirements 3.6**

### Property 8: No password is ever written, logged, or returned

*For any* password string supplied to `install_admin_key`, SHALL NOT appear in: the function's return value, any exception message it raises, any audit log entry appended during the call, or any text passed to a logger.

**Validates: Requirements 3.7**

### Property 9: The MCP forced-command entry always wraps the configured command

*For any* MCP server command string, the `authorized_keys` line produced by `install_mcp_key_forced_command` SHALL start with the literal prefix `restrict,command="` immediately followed by that exact command string.

**Validates: Requirements 3.10**

### Property 10: Admin_Key and MCP_Key installers never produce each other's line shape

*For any* key installation call, the line produced by `install_admin_key` SHALL NOT contain the substring `restrict,command="`, and the line produced by `install_mcp_key_forced_command` SHALL always contain it.

**Validates: Requirements 3.11**

### Property 11: Remote execution and MCP transport never cross key identities

*For any* `PiHost` and any `MCPServerEntry`, the SSH argv constructed by `remote_exec` SHALL reference the Admin_Key path and SHALL NOT reference any configured `MCPServerEntry.mcp_key_path`; the SSH argv constructed by `MCPClientManager` for that entry SHALL reference `entry.mcp_key_path` and SHALL NOT reference the Admin_Key path.

**Validates: Requirements 3.12**

### Property 12: Unknown alias errors list exactly the known aliases

*For any* `HostInventory` and any alias string not present in it, `remote_exec` SHALL return an error whose content is exactly the sorted list of aliases currently in that inventory.

**Validates: Requirements 4.2**

### Property 13: Remote execution always disables password prompts

*For any* alias and command passed to `remote_exec`, the constructed SSH argv SHALL contain the `BatchMode=yes` option exactly once.

**Validates: Requirements 4.6**

### Property 14: Remote execution always displays target and command before running

*For any* alias and command passed to `remote_exec`, the console output produced before the underlying subprocess call is made SHALL contain both the alias and the literal command text.

**Validates: Requirements 4.7**

### Property 15: SSH argv for MCP servers always carries the required option set

*For any* `MCPServerEntry`, the SSH argv constructed to start that server SHALL contain all of: `-i <entry.mcp_key_path>`, `-o BatchMode=yes`, `-o StrictHostKeyChecking=yes` together with `-o UserKnownHostsFile=<entry.known_hosts_path>`, `-o ServerAliveInterval=30`, and `-F none`.

**Validates: Requirements 5.2**

### Property 16: MCP_Settings_File entries round-trip through save/load

*For any* list of valid `MCPServerEntry` records, saving them to the MCP_Settings_File and loading it back SHALL produce an equal list of records with all fields preserved.

**Validates: Requirements 5.3**

### Property 17: Exposed tool list excludes every Internal_Confirm_Tool and preserves the rest

*For any* list of tool specs returned by an MCP server, the list exposed to the LLM SHALL equal exactly the subset of input tool specs whose name does not end in `_confirm_action`, with name, description, and input schema unchanged for each retained tool.

**Validates: Requirements 5.6**

### Property 18: Calling an unlisted tool is always rejected

*For any* MCP server's listed tool names and any `tool_name` not among them, `call_tool` SHALL return an error referencing that `tool_name` and SHALL NOT forward any call to the underlying server.

**Validates: Requirements 5.7**

### Property 19: Internal_Confirm_Tool names are always rejected from LLM-initiated calls

*For any* tool name ending in `_confirm_action`, `call_tool` (the entry point reachable from LLM tool calls) SHALL reject it and SHALL NOT forward it to the underlying server, regardless of whether that name appears in the server's listed tools.

**Validates: Requirements 5.14**

### Property 20: Per-call timeout defaults to 20 seconds and honors an override

*For any* `MCPServerEntry`, the per-call timeout used by `call_tool` SHALL equal `entry.timeout_seconds` when it is set, and SHALL equal 20 when the entry omits it.

**Validates: Requirements 5.9, 5.10**

### Property 21: Failed MCP calls always return an error result instead of raising

*For any* exception raised by the underlying transport during `call_tool`, the function SHALL return a `ToolResult` with `ok = False` and a non-empty error message rather than propagating the exception.

**Validates: Requirements 5.11**

### Property 22: Confirming a parked action calls exactly the matching Internal_Confirm_Tool

*For any* `ToolResult` with `is_parked_action = True` carrying a `confirm_tool_name` and `action_id`, confirming it at the terminal SHALL result in exactly one call to the underlying server's `confirm_tool_name` with that `action_id`, and no other confirm-tool call.

**Validates: Requirements 5.13**

### Property 23: Unreachable servers are isolated without affecting others

*For any* set of configured `MCPServerEntry` values where some subset fail to connect (connection error or host-key mismatch), `connect_all` SHALL return successfully-connected servers only, SHALL emit exactly one warning per failed alias naming that alias, and SHALL leave every successfully-connected server's tools available.

**Validates: Requirements 5.15**

### Property 24: Tool listing partitions exposed tools by server alias with no loss or duplication

*For any* set of connected servers and their exposed tool lists, `list_tools`'s grouped output SHALL have groups that are pairwise disjoint and whose union equals exactly the full set of exposed tools across all servers.

**Validates: Requirements 5.16**

### Property 25: Safe mode and destructive commands always gate execution behind confirmation

*For any* command or MCP tool call, and any combination of (safe mode on/off, command classified as destructive or not): `confirm()` SHALL be invoked before the underlying execution happens whenever safe mode is on, or whenever the command is classified as a Destructive_Command (regardless of safe-mode state); the Confirmation_Prompt text SHALL contain the target and the full command.

**Validates: Requirements 1.4, 5.17, 6.1**

### Property 26: Rejecting a confirmation always prevents execution

*For any* command or MCP tool call, if `confirm()` returns `False`, the underlying subprocess call or MCP forward call SHALL NOT occur, and the returned message SHALL indicate rejection.

**Validates: Requirements 6.2**

### Property 27: Every execution appends exactly one matching audit record

*For any* sequence of executed local or remote commands, after each execution completes the audit log SHALL gain exactly one new line whose target, command, and exit code match that execution, appended in execution order.

**Validates: Requirements 6.3**

### Property 28: Redaction removes secret-shaped substrings and leaves a marker

*For any* text containing a password- or token-shaped substring (matching the redaction patterns), `redact()`'s output SHALL NOT contain that original substring and SHALL contain a redaction marker in its place.

**Validates: Requirements 6.4**

### Property 29: The secret scanner separates secret-bearing text from allow-listed-only text

*For any* text composed of only `*.local` hostnames and allow-listed placeholder values, `scan_text` SHALL report zero findings; *for any* text additionally containing at least one instance of an AKIA-style key, a PEM header, a `password=`/`secret_key=` assignment, an IPv4 address, or a MAC address, `scan_text` SHALL report at least one finding.

**Validates: Requirements 7.4, 7.5**

### Property 30: Findings never include the matched secret value

*For any* text containing a secret-pattern match, the rendered `Finding` SHALL contain the file path and line number but SHALL NOT contain the actual matched secret substring.

**Validates: Requirements 7.6**

### Property 31: Permission checks correctly classify directory and file modes

*For any* octal permission mode applied to the Private_Config_Dir, `check_permissions` SHALL report it as passing if and only if the mode is exactly `700`; *for any* octal permission mode applied to a file inside it, SHALL report it as passing if and only if the mode is exactly `600`.

**Validates: Requirements 8.6**

### Property 32: Steering file installation never overwrites without consent

*For any* pre-existing content at the Global_Steering_File path, calling `install_steering_profile` with `force = False` and the user declining the overwrite prompt SHALL leave the file's content unchanged.

**Validates: Requirements 9.9**

### Property 33: Failing checks always carry a fix command

*For any* list of `CheckResult` values, every entry with `passed = False` in the doctor report SHALL have a non-null `fix_command`.

**Validates: Requirements 11.3**

### Property 34: A deployment plan always confirms once before its first step

*For any* non-empty list of deployment steps, `deploy_plan` SHALL invoke `confirm()` exactly once before the first underlying `remote_exec` call, regardless of the number of steps.

**Validates: Requirements 12.1**

### Property 35: An existing target file always triggers an extra overwrite confirmation

*For any* deployment step that writes a file, if a prior check reports the target path already exists on the Pi_Host, `deploy_plan` SHALL call `confirm()` for that step before writing; if the path does not exist, no additional confirmation beyond the plan-level one SHALL be requested for that step.

**Validates: Requirements 12.3**

### Property 36: Secrets never appear on the command line, in output, or in the audit log

*For any* secret value transferred during a deployment step, the constructed remote command string, the captured terminal output, and the resulting audit log entry SHALL NOT contain that literal secret value.

**Validates: Requirements 12.6**

### Property 37: Smoke-check classification is consistent with the reported service status

*For any* `systemctl is-active`-style status string returned by the target host, `deploy_smoke_check` SHALL classify the deployment as passed if and only if the status indicates an active/running state.

**Validates: Requirements 12.7**

### Property 38: A failed smoke check stops further changes

*For any* deployment whose smoke check fails, SHALL NOT issue any further `remote_exec` call after reporting the failure.

**Validates: Requirements 12.8**


<invoke name="prework">
<parameter name="featureName">homelab-cli-agent

## Error Handling

The design follows the error-handling convention already established in `agent/tools.py`: every `@tool` function catches its own exceptions and returns a descriptive `"[Error] ..."` string rather than letting an exception propagate into the `strands.Agent` loop (Requirement 1.5). New homelab tools follow the same contract.

| Failure | Handling |
|---|---|
| Host_Inventory file missing | `InventoryFileMissingError` caught at the CLI/tool boundary, message names the expected path and the `myagent host init` command (Req 2.6) |
| Unknown alias in `remote_exec` | Caught before any SSH subprocess is spawned; returns an error listing current aliases (Req 4.2) |
| Ambiguous Role_Tag | `AmbiguousRoleError` caught at the CLI/tool boundary, message lists the matching aliases and asks the user to pick one (Req 2.9) |
| Deployment on a disallowed host | Checked before any remote command; refusal names the `deployment_allowed` flag (Req 2.10) |
| SSH connect failure/timeout (15s) | `subprocess.run(..., timeout=15)` for the connect phase; `TimeoutExpired`/non-zero exit caught and surfaced as the failure reason (Req 4.3) |
| Remote command exceeding 120s | `subprocess.run(..., timeout=120)` on the exec phase; on `TimeoutExpired`, the child SSH process is terminated and a timeout error is returned (Req 4.4) |
| MCP server unreachable / host-key mismatch at startup | Caught per-entry inside `connect_all`; that server is skipped, a warning naming its alias is emitted, other servers proceed normally (Req 5.15) |
| MCP tool call exceeding the per-call timeout | Enforced with `asyncio.wait_for`/thread-based timeout around the underlying MCP call; on expiry the call is cancelled and a timeout error is returned to the LLM (Req 5.9) |
| MCP tool call raising an exception | Caught in `call_tool`, converted to `ToolResult(ok=False, ...)` (Req 5.11) |
| Call to an unlisted or Internal_Confirm_Tool name | Rejected before any network call, with an error naming the tool (Req 5.7, 5.14) |
| User rejects a Confirmation_Prompt | No subprocess/MCP call is made; a rejection string is returned to the LLM (Req 6.2) |
| Secret found in staged changes | Pre-commit hook exits non-zero; findings are printed with file/line but never the matched value (Req 7.4, 7.6) |
| Smoke check failure after deployment | Reports the failing check and a log excerpt; `deploy_plan` stops issuing further steps (Req 12.8) |
| Any other tool-level exception (file I/O, YAML parse, subprocess spawn failure) | Caught at the tool boundary, logged to the audit log as a failed execution where applicable, and surfaced as an `[Error] ...` string to the LLM |

## Testing Strategy

**Dual approach.** Unit/example tests cover fixed scenarios, specific messages, and file-format/content checks (e.g. exact placeholder content of `hosts.example.yml`, the exact README sections, the shape of generated systemd/venv deployment step templates). Property-based tests cover the 38 correctness properties above, each as a single property-based test run for a minimum of 100 iterations.

**Library.** Python target — use `hypothesis` (already idiomatic for this kind of pure-logic testing in the Python ecosystem; no new runtime dependency beyond adding it to a `requirements-dev.txt`, since it is test-only and not needed at runtime).

**Isolation for testability.** All new modules are designed so the logic under property test is pure or side-effect-isolated behind a narrow seam:
- `inventory.py`, `git_secrets.py` (`scan_text`), `safety.py` (`is_destructive`, `redact`), argv-construction in `remote_tools.py`/`ssh_provision.py`/`mcp_client.py`, and `doctor.py` (`check_permissions`) are pure functions over their inputs — tested directly with Hypothesis strategies generating `PiHost`/`MCPServerEntry` records, YAML/ssh-config fixture text, secret-shaped strings, and permission bit patterns.
- `subprocess.run` (for `ssh`/`scp`/`systemctl`), the MCP transport, and `confirm()` are injected as parameters or monkeypatched with fakes in property tests, so iteration count stays cheap (no real network/SSH calls during the 100+ iteration runs). Properties 11, 13, 15 inspect constructed argv lists rather than actually spawning SSH.
- Properties 3, 6, 7, 12, 16, 17, 23, 24 operate purely on in-memory data structures (`HostInventory`, `MCPServerEntry` lists, ssh-config text, tool-spec lists) with no I/O beyond temp files.

**Property test tagging.** Each property test is tagged with a comment referencing its design property, e.g.:

```python
# Feature: homelab-cli-agent, Property 17: Exposed tool list excludes every
# Internal_Confirm_Tool and preserves the rest
@given(tool_specs=tool_spec_lists())
@settings(max_examples=100)
def test_confirm_tools_filtered(tool_specs):
    ...
```

**Unit/example tests** cover, among others:
- `hosts.example.yml` contains exactly the five specified placeholder aliases/roles (Req 2.3)
- `mcp_servers.example.yml` / `.env.example` tracked, real files git-ignored (Req 5.4, 7.2, 7.3)
- Admin_Key generation produces a 600-mode Ed25519 key pair; MCP_Key generation produces a distinct key pair (Req 3.1, 3.9)
- `install_mcp_key_forced_command` / `harden_password_auth` against a mocked SSH transport (Req 3.5, 3.13)
- Deployment step templates for "install service" (dedicated user, mode 600 config, systemd unit) and "Python service" (venv, hash-verified deps) contain the expected commands (Req 12.4, 12.5)
- `doctor` reports each of its named checks and the README documents installation, SSH setup, MCP configuration, Existing_Backup paths, and Secret_Scanner usage (Req 11.1, 11.2)
- Pre-commit hook installation creates an executable `.git/hooks/pre-commit` (Req 7.7)
- Safe mode defaults to on with no CLI flag, off only with the explicit `--unsafe` flag (Req 6.5)

**Integration tests** (1-3 examples each, run against a local test SSH target or fully mocked subprocess, not property-based) cover:
- End-to-end `remote_exec` against a real/sandboxed SSH host (Req 4.1, 4.5)
- SSH connect timeout and 120s run timeout behavior against a deliberately slow/unreachable target (Req 4.3, 4.4)
- End-to-end MCP server startup and tool discovery against a local STDIO test server (Req 5.5, 5.8)
- MCP per-call timeout against a server that intentionally hangs (Req 5.9 edge case)
- `ssh-agent` key addition when an agent is running (Req 3.8)
- Git history secret audit against a small fixture repository with known seeded secrets in history (Req 7.8)
- Backup-location reachability check in `doctor` (Req 8.7)

**Not tested / out of scope for this feature:** familIA_Assistant access and AWS credential handling are explicitly not implemented in this version (Req 13.1, 13.2), so no tests are written for them. Separation-of-concerns criteria that describe code organization rather than runtime behavior (e.g. Req 8.1, 8.8, 9.1-9.8 content-only criteria, 10.1-10.3) are verified by code review and the example-based content checks above rather than automated property tests.
