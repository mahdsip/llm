# Implementation Plan: Homelab CLI Agent

## Overview

The design uses Python (Strands Agents SDK, `hypothesis` for property tests), so all tasks use Python and are added to `myagent-local` in a new `agent/homelab/` package. Existing `agent/tools.py`, `agent/config.py`, and `agent/main.py` are extended, not rewritten. Pure logic is built first (models, inventory, safety, argv builders, scanner), then SSH provisioning and the MCP client, then deployment, diagnostics, CLI wiring, and README.

Ground rules for every task:

- Tests MUST use `tmp_path`, a temporary `HOME`, fakes for `subprocess.run`, the MCP transport, and `confirm()`. No test or task may touch the real `~/.ssh`, `~/.kiro`, real Pi hosts, or the real Private_Config_Dir.
- Never create, commit, or print real data (IPs, hostnames beyond `*.local` placeholders, passwords, tokens, keys). Fixtures use placeholder values only.
- Commands that create SSH keys, edit `~/.ssh`, install `~/.kiro/steering` files, install git hooks, or contact real hosts (`ssh-setup`, `mcp-key-setup`, `install-profile`, `repo-setup`, `discover-hosts`) are implemented as code but are NEVER executed by the coding agent. The user runs them manually after review.
- Each property test lives in its own file `myagent-local/tests/property/test_pNN_<name>.py`, runs at least 100 examples, and starts with the comment `# Feature: homelab-cli-agent, Property N: <title>`.

## Tasks

- [x] 1. Set up project structure, models, and test tooling
  - [x] 1.1 Create the `agent/homelab/` package skeleton and shared models
    - Create `agent/homelab/__init__.py` and `agent/homelab/models.py` with `PiHost`, `MCPServerEntry`, `ToolResult`, `Finding`, `CheckResult`, `AuditRecord` dataclasses from the design
    - Create `agent/homelab/errors.py` with `InventoryFileMissingError`, `HostNotFoundError`, `AmbiguousRoleError`
    - Add `requirements-dev.txt` (`pytest`, `hypothesis`, `pyyaml`), add `PyYAML` and the MCP SDK dependency to `requirements.txt`/`pyproject.toml`, and create `tests/` and `tests/property/` with a `conftest.py` providing `tmp_path`-based private-dir and fake-HOME fixtures
    - _Requirements: 2.2, 5.3, 7.1_

  - [x] 1.2 Add tracked example files and `.gitignore` rules
    - Create `hosts.example.yml` with aliases `mcpserver`, `pidata`, `nextcloudpi`, `pimonitor`, `openvoice`, roles `mcp`, `backup-data`, `nextcloud`, `monitoring`, `voice`, placeholder SSH users, and `.local` hostnames only
    - Create `mcp_servers.example.yml` with placeholder values and extend `.env.example` with placeholder homelab keys (Private_Config_Dir override, optional notes path, optional backup location)
    - Update the repository `.gitignore` to exclude `.env`, real `hosts.yml`, real `mcp_servers.yml`, Private_Config_Dir contents, SSH private keys, `known_hosts.*`, and `audit.log`
    - _Requirements: 2.3, 5.4, 7.2, 7.3_

- [x] 2. Implement Private_Config_Dir and Host_Inventory
  - [x] 2.1 Implement `agent/homelab/private_config.py`
    - `private_config_dir()` (env `MYAGENT_HOMELAB_DIR`, default `~/.config/myagent-homelab`), `ensure_private_config_dir()` (mode 700), `check_permissions()` (dir 700, files 600)
    - Refuse a Private_Config_Dir located inside a git repository
    - _Requirements: 7.1, 8.1, 8.2, 8.6_

  - [x] 2.2 Implement `agent/homelab/inventory.py`
    - `HostInventory.load/save/get/resolve_role/aliases/add` with YAML persistence and `.local` hostname validation
    - Raise `InventoryFileMissingError` naming the expected path and the `myagent host init` command; raise `AmbiguousRoleError` listing the matching aliases
    - Add a `host init` helper that writes a starter `hosts.yml` copied from `hosts.example.yml` into the Private_Config_Dir
    - _Requirements: 2.1, 2.2, 2.5, 2.6, 2.7, 2.8, 2.9_

  - [x]* 2.3 Write property test for permission checks
    - **Property 31: Permission checks correctly classify directory and file modes**
    - **Validates: Requirements 8.6**

  - [x]* 2.4 Write property test for inventory round trip
    - **Property 2: Host_Inventory round-trips through save/load**
    - **Validates: Requirements 2.2**

  - [x]* 2.5 Write property test for adding hosts
    - **Property 3: Adding a discovered host grows the inventory and preserves existing entries**
    - **Validates: Requirements 2.5**

  - [x]* 2.6 Write property test for role resolution
    - **Property 4: Role resolution returns the unique match or signals ambiguity correctly**
    - **Validates: Requirements 2.8, 2.9**

  - [x]* 2.7 Write unit tests for inventory and example files
    - Check `hosts.example.yml` has exactly the five aliases and roles, missing-file message content, and that `.gitignore` excludes the real files
    - _Requirements: 2.3, 2.6, 5.4, 7.2, 7.3_

- [x] 3. Implement safety, redaction, and audit logging
  - [x] 3.1 Implement `agent/homelab/safety.py`
    - `is_destructive`, `confirm`, `redact`, `append_audit_log` (tab-separated, in Private_Config_Dir, redacted before writing), and a shared `gate()` helper that applies safe mode / destructive confirmation and returns a rejection message when declined
    - Generalize the existing safe-mode shim in `agent/main.py` into this module (shim removal happens in task 13)
    - _Requirements: 1.4, 5.17, 6.1, 6.2, 6.3, 6.4, 6.5_

  - [x]* 3.2 Write property test for redaction
    - **Property 28: Redaction removes secret-shaped substrings and leaves a marker**
    - **Validates: Requirements 6.4**

  - [x]* 3.3 Write property test for confirmation gating
    - **Property 25: Safe mode and destructive commands always gate execution behind confirmation**
    - **Validates: Requirements 1.4, 5.17, 6.1**

  - [x]* 3.4 Write property test for rejection
    - **Property 26: Rejecting a confirmation always prevents execution**
    - **Validates: Requirements 6.2**

  - [x]* 3.5 Write property test for audit log
    - **Property 27: Every execution appends exactly one matching audit record**
    - **Validates: Requirements 6.3**

  - [x]* 3.6 Write unit tests for destructive-command detection
    - Cover `rm -rf`, `mkfs`, `dd`, `reboot`, firewall, user, and `sshd_config` commands, plus benign commands
    - _Requirements: 6.1_

- [x] 4. Implement remote execution tools
  - [x] 4.1 Implement `agent/homelab/remote_tools.py`
    - Pure argv builders for ssh/scp using the Admin_Key, `BatchMode=yes`, `ConnectTimeout=15`; `@tool remote_exec` (120 s run timeout, prints alias and command before running, unknown-alias error listing sorted aliases) and `@tool remote_file_transfer` (upload/download)
    - Route through `safety.gate`, `redact`, and `append_audit_log`; catch all exceptions and return `[Error] ...` strings
    - _Requirements: 1.5, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 3.12_

  - [x]* 4.2 Write property test for tool failures
    - **Property 1: Tool failures never raise, always return an error string**
    - **Validates: Requirements 1.5**

  - [x]* 4.3 Write property test for unknown alias errors
    - **Property 12: Unknown alias errors list exactly the known aliases**
    - **Validates: Requirements 4.2**

  - [x]* 4.4 Write property test for BatchMode
    - **Property 13: Remote execution always disables password prompts**
    - **Validates: Requirements 4.6**

  - [x]* 4.5 Write property test for pre-execution display
    - **Property 14: Remote execution always displays target and command before running**
    - **Validates: Requirements 4.7**

  - [x]* 4.6 Write unit tests for remote tools with a faked subprocess
    - Cover connect failure, 15 s and 120 s timeouts, and scp upload/download argv
    - _Requirements: 4.1, 4.3, 4.4, 4.5_

- [x] 5. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Implement SSH provisioning and discovery
  - [x] 6.1 Implement pure helpers in `agent/homelab/ssh_provision.py`
    - Idempotent managed-block writer for an ssh config text (`# myagent:<alias> start/end` markers), `authorized_keys` line builders (plain Admin_Key line and `restrict,command="<cmd>" ` MCP line), idempotent append, and ssh-keygen/ssh-copy-id/ssh argv builders
    - All file paths are parameters so tests use temporary directories
    - _Requirements: 3.3, 3.6, 3.10, 3.11_

  - [x] 6.2 Implement `SSHProvisioner` flows in `agent/homelab/ssh_provision.py`
    - `ensure_admin_key` (Ed25519, passphrase, mode 600), `ensure_mcp_key` (distinct file), `install_admin_key` (one-time password via interactive prompt, never stored or logged), `install_mcp_key_forced_command`, `write_ssh_config_entry`, `verify_access` (`BatchMode=yes`, `PasswordAuthentication=no`), `harden_password_auth` (verified login plus confirmation), `pin_known_hosts` (shows fingerprint, writes after confirmation), ssh-agent add when `SSH_AUTH_SOCK` is set
    - Never run against real hosts from tests; flows are executed only by the user through the CLI
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.13_

  - [x] 6.3 Implement `agent/homelab/discovery.py`
    - `scan_ssh_hosts` using stdlib sockets on TCP/22, returning `.local` names only; raw IPs are never persisted or logged
    - Only add to the inventory after explicit user selection
    - _Requirements: 2.4, 2.5, 7.9_

  - [x]* 6.4 Write property test for ssh config preservation
    - **Property 6: Writing an SSH config entry preserves every other entry**
    - **Validates: Requirements 3.3**

  - [x]* 6.5 Write property test for idempotent installs
    - **Property 7: Key installation and config-entry writing are idempotent**
    - **Validates: Requirements 3.6**

  - [x]* 6.6 Write property test for password handling
    - **Property 8: No password is ever written, logged, or returned**
    - **Validates: Requirements 3.7**

  - [x]* 6.7 Write property test for forced-command prefix
    - **Property 9: The MCP forced-command entry always wraps the configured command**
    - **Validates: Requirements 3.10**

  - [x]* 6.8 Write property test for key line shapes
    - **Property 10: Admin_Key and MCP_Key installers never produce each other's line shape**
    - **Validates: Requirements 3.11**

  - [x]* 6.9 Write unit tests for provisioning with a mocked transport
    - Use a fake HOME and fake `ssh`/`ssh-keygen` runners; check key file mode 600, Admin_Key differs from MCP_Key, hardening requires prior verified login, discovery output contains no IPs
    - _Requirements: 3.1, 3.4, 3.5, 3.9, 3.13, 2.4_

- [x] 7. Implement the MCP client over SSH STDIO
  - [x] 7.1 Implement settings and argv builder in `agent/homelab/mcp_client.py`
    - `load_settings`/`save_settings` for `mcp_servers.yml` (default timeout 20), and a pure `build_ssh_argv(entry)` with `-i <mcp_key>`, `BatchMode=yes`, `StrictHostKeyChecking=yes`, `UserKnownHostsFile=<pinned>`, `ServerAliveInterval=30`, `-F none`
    - _Requirements: 5.1, 5.2, 5.3, 5.10, 5.18_

  - [x] 7.2 Implement `MCPClientManager` in `agent/homelab/mcp_client.py`
    - `connect_all` using Strands `MCPClient` with `stdio_client` over the ssh argv; per-server failure isolation with one warning naming the alias; `list_tools` grouped by alias with every `*_confirm_action` tool filtered out; `call_tool` rejecting unlisted and confirm-tool names, applying per-call timeout, returning `ToolResult(ok=False, ...)` on errors; `confirm_parked_action` as the only path to confirm tools, with a transport injection seam for tests
    - _Requirements: 5.1, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 5.11, 5.13, 5.14, 5.15, 5.16, 5.18_

  - [x]* 7.3 Write property test for settings round trip
    - **Property 16: MCP_Settings_File entries round-trip through save/load**
    - **Validates: Requirements 5.3**

  - [x]* 7.4 Write property test for ssh argv options
    - **Property 15: SSH argv for MCP servers always carries the required option set**
    - **Validates: Requirements 5.2**

  - [x]* 7.5 Write property test for timeouts
    - **Property 20: Per-call timeout defaults to 20 seconds and honors an override**
    - **Validates: Requirements 5.9, 5.10**

  - [x]* 7.6 Write property test for tool filtering
    - **Property 17: Exposed tool list excludes every Internal_Confirm_Tool and preserves the rest**
    - **Validates: Requirements 5.6**

  - [x]* 7.7 Write property test for unlisted tools
    - **Property 18: Calling an unlisted tool is always rejected**
    - **Validates: Requirements 5.7**

  - [x]* 7.8 Write property test for confirm-tool rejection
    - **Property 19: Internal_Confirm_Tool names are always rejected from LLM-initiated calls**
    - **Validates: Requirements 5.14**

  - [x]* 7.9 Write property test for failed calls
    - **Property 21: Failed MCP calls always return an error result instead of raising**
    - **Validates: Requirements 5.11**

  - [x]* 7.10 Write property test for parked action confirmation
    - **Property 22: Confirming a parked action calls exactly the matching Internal_Confirm_Tool**
    - **Validates: Requirements 5.13**

  - [x]* 7.11 Write property test for server isolation
    - **Property 23: Unreachable servers are isolated without affecting others**
    - **Validates: Requirements 5.15**

  - [x]* 7.12 Write property test for grouped listing
    - **Property 24: Tool listing partitions exposed tools by server alias with no loss or duplication**
    - **Validates: Requirements 5.16**

  - [x]* 7.13 Write property test for key separation
    - **Property 11: Remote execution and MCP transport never cross key identities**
    - **Validates: Requirements 3.12**

  - [x]* 7.14 Write integration test against a local STDIO test MCP server
    - Use a local Python STDIO MCP server (no SSH, no network) to check tool discovery, forwarding, and a hanging-call timeout
    - _Requirements: 5.5, 5.8, 5.9_

- [x] 8. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. Implement deployment orchestration
  - [x] 9.1 Implement `agent/homelab/deploy.py`
    - `@tool deploy_plan` (refuses hosts with `deployment_allowed` false naming the flag, one plan-level confirmation, per-step overwrite confirmation when the target file exists, stops at first failure) and `@tool deploy_smoke_check` (`systemctl is-active` plus journal excerpt on failure, no further changes after failure)
    - Step templates: dedicated service user, config mode 600 owned by that user, systemd unit, Python venv with hash-verified deps, secrets transferred with `scp` and never placed on a command line, output, prompt, or audit log
    - Orchestrate through `remote_exec` and `safety`; do not reimplement SSH handling
    - _Requirements: 2.10, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7, 12.8_

  - [x]* 9.2 Write property test for disallowed hosts
    - **Property 5: Deployment is refused for hosts not allowed to deploy**
    - **Validates: Requirements 2.10**

  - [x]* 9.3 Write property test for single plan confirmation
    - **Property 34: A deployment plan always confirms once before its first step**
    - **Validates: Requirements 12.1**

  - [x]* 9.4 Write property test for overwrite confirmation
    - **Property 35: An existing target file always triggers an extra overwrite confirmation**
    - **Validates: Requirements 12.3**

  - [x]* 9.5 Write property test for secret handling
    - **Property 36: Secrets never appear on the command line, in output, or in the audit log**
    - **Validates: Requirements 12.6**

  - [x]* 9.6 Write property test for smoke-check classification
    - **Property 37: Smoke-check classification is consistent with the reported service status**
    - **Validates: Requirements 12.7**

  - [x]* 9.7 Write property test for stop on failure
    - **Property 38: A failed smoke check stops further changes**
    - **Validates: Requirements 12.8**

  - [x]* 9.8 Write unit tests for deployment step templates
    - Check service user, mode 600, systemd unit, venv with hash-verified install, and idempotent script shape
    - _Requirements: 12.2, 12.4, 12.5_

- [x] 10. Implement the Secret_Scanner
  - [x] 10.1 Implement `agent/homelab/git_secrets.py`
    - `scan_text`, `scan_staged_changes`, `scan_history`, `install_pre_commit_hook`, plus a `python -m agent.homelab.git_secrets scan-staged` entry point
    - Patterns: `AKIA[0-9A-Z]{16}`, `-----BEGIN`, `password`/`secret_key` assignments, IPv4, MAC; allow `*.local` and an allow-list; findings carry only file path, line number, and pattern name
    - _Requirements: 7.4, 7.5, 7.6, 7.7, 7.8_

  - [x]* 10.2 Write property test for scanner classification
    - **Property 29: The secret scanner separates secret-bearing text from allow-listed-only text**
    - **Validates: Requirements 7.4, 7.5**

  - [x]* 10.3 Write property test for finding output
    - **Property 30: Findings never include the matched secret value**
    - **Validates: Requirements 7.6**

  - [x]* 10.4 Write unit tests for hook installation and history scan
    - Use a temporary git repository: hook file is executable, a staged fake secret blocks the commit, a seeded historical secret is reported
    - _Requirements: 7.7, 7.8_

- [x] 11. Implement doctor and steering profile installer
  - [x] 11.1 Implement `agent/homelab/doctor.py`
    - `run_checks` covering Ollama reachability, Admin_Key presence, MCP_Key presence and separation, inventory validity, MCP reachability, Private_Config_Dir permissions, pre-commit hook, optional backup location reachability; every failing check carries a `fix_command`; `backup_paths()` listing paths the Existing_Backup must include (no SSH private keys, no backup creation)
    - _Requirements: 8.3, 8.5, 8.6, 8.7, 8.8, 11.2, 11.3_

  - [x]* 11.2 Write property test for fix commands
    - **Property 33: Failing checks always carry a fix command**
    - **Validates: Requirements 11.3**

  - [x] 11.3 Implement `agent/homelab/steering.py`
    - `install_steering_profile(force=False)` writing `~/.kiro/steering/homelab-profile.md` with `inclusion: always` from a static template (placeholder aliases only, no real names, emails, IPs, or secrets), creating the directory if absent and prompting before any overwrite
    - Content covers environment, language preferences, privacy convention, Private_Config_Dir plus Existing_Backup, NextCloudPi `homelab` folder, and agent behavior rules
    - Tests must set a fake HOME; the coding agent MUST NOT write to the real `~/.kiro`
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9_

  - [x]* 11.4 Write property test for steering overwrite
    - **Property 32: Steering file installation never overwrites without consent**
    - **Validates: Requirements 9.9**

- [x] 12. Checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 13. Wire everything into the CLI
  - [x] 13.1 Implement `agent/homelab/mcp_tools.py`
    - Wrap each exposed MCP tool as a Strands tool callable that applies `safety.gate`, detects Parked_Actions, shows details in the terminal, asks the user, and calls `confirm_parked_action` only from that terminal flow
    - _Requirements: 5.6, 5.8, 5.12, 5.13, 5.14, 5.17_

  - [x] 13.2 Add CLI subcommands in `agent/main.py`
    - Add `ssh-setup`, `mcp-key-setup`, `discover-hosts`, `host init`, `list-tools`, `doctor`, `install-profile`, `repo-setup`, `scan-history` as argparse sub-parsers; keep the no-subcommand chat behavior unchanged
    - Make safe mode the default and add `--unsafe` as the only way to disable it; remove the old shim in favor of `safety.py`
    - Handlers only call the module functions; they are run by the user, not by the coding agent
    - _Requirements: 2.4, 3.1, 3.9, 6.5, 7.7, 7.8, 8.5, 9.9, 11.2, 5.16_

  - [x] 13.3 Wire tools and system prompt in `agent/main.py`
    - Add `remote_exec`, `remote_file_transfer`, `deploy_plan`, `deploy_smoke_check` when the inventory loads; add MCP tools from `connect_all` with warnings for unreachable servers; extend `SYSTEM_PROMPT` with alias-based addressing, role resolution, and the NextCloudPi `homelab` notes statement (do not invent private values)
    - Where a notes mount path is configured in the Private_Config_Dir, allow `file_read` and `rag_search` to read it
    - _Requirements: 2.7, 2.8, 5.5, 5.15, 10.1, 10.2, 10.3_

  - [x]* 13.4 Write unit tests for CLI wiring
    - Safe mode on by default and off only with `--unsafe`, subcommands parse, chat default unchanged, system prompt contains the notes statement, missing inventory prints the expected message
    - _Requirements: 6.5, 2.6, 10.1_

- [x] 14. Document setup
  - [x] 14.1 Update `myagent-local/README.md` (or repo README)
    - Add sections for installation, SSH setup, MCP configuration, Private_Config_Dir path and the files the Existing_Backup must include, SSH private key exclusion, and Secret_Scanner usage
    - Placeholders only: `*.local` names, no IPs, no real values; state that the Homelab_Notes content is not stored in the repository
    - _Requirements: 7.9, 7.10, 8.3, 8.4, 11.1_

- [x] 15. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 16. Fix MCP key installation and MCP connection error output
  - [x] 16.1 Install the MCP_Key into the MCP login user's account
    - Bug found in real use: `SSHProvisioner.install_mcp_key_forced_command` in `agent/homelab/ssh_provision.py` appends the forced-command line to the admin user's `~/.ssh/authorized_keys` (`host.ssh_user` from `hosts.yml`), but the MCP client logs in as the `ssh_user` of the `MCP_Settings_File` entry, so login fails with "Permission denied (publickey)"
    - Take the target MCP user from the `MCPServerEntry` (pass the entry or its `ssh_user` into `setup_mcp` and `install_mcp_key_forced_command`) and update the `mcp-key-setup` handler in `agent/main.py`
    - Connect with the Admin_Key as the admin user, resolve the MCP user's home with `getent passwd`, then use sudo with an interactive tty so sudo can prompt: create `<home>/.ssh` (mode 700, owned by the MCP user), APPEND the `restrict,command="..."` line to `<home>/.ssh/authorized_keys` (never overwrite; existing keys such as the familIA OVOS proxy key must be kept), chown to the MCP user, chmod 600
    - Keep it idempotent: read the file via sudo and skip when the key material is already present
    - Pass the line over stdin, never through an unquoted command line; never write the MCP key into the admin user's `authorized_keys`
    - After install, verify by running the exact MCP argv from `mcp_client.build_ssh_argv` with stdin closed, and report success or the failure clearly
    - _Requirements: 3.9, 3.10, 3.11, 3.6, 5.1, 5.2_

  - [x] 16.2 Replace the raw traceback on MCP connection failure with a single warning line
    - Observed in real use: an unreachable or denied MCP server prints the ssh stderr, a large Strands/mcp ExceptionGroup traceback, and a RuntimeWarning "coroutine ... was never awaited" before the existing warning
    - Fix `StrandsTransport` and `connect_all` in `agent/homelab/mcp_client.py`, and the `list-tools` and chat wiring in `agent/main.py`, so the user sees one warning naming the alias plus a short reason (for example the first ssh stderr line such as "Permission denied (publickey)")
    - Emit full detail only at DEBUG log level, suppress the unawaited-coroutine warning, and make sure the failed client is stopped cleanly
    - _Requirements: 5.15, 5.5_

  - [x] 16.3 Make `mcp_servers.example.yml` and the README consistent
    - In `mcp_servers.example.yml`, set the alias to `mcpserver` (equal to the `hosts.yml` alias), add a note that `ssh_user: familia-mcp` is a placeholder, and set `command: /opt/familia-mcp/venv/bin/familia-mcp`
    - In `myagent-local/README.md`, state that the alias must match in both files and that the MCP key is installed into the MCP user's home via sudo
    - Placeholders only, no real values
    - _Requirements: 5.4, 11.1_

  - [x] 16.4 Write unit and property tests for the fixes
    - Using a fake runner, prove the MCP key is appended to the MCP user's home via sudo and never to the admin user's file, existing lines are preserved, and a repeated install does not duplicate the line
    - Prove a failing transport produces exactly one warning line and no traceback on stdout or stderr
    - Update existing tests as needed and keep Properties 7, 9, 10, 11, and 23 passing
    - _Requirements: 3.6, 3.9, 3.10, 3.11, 5.1, 5.2, 5.15_

  - [x] 16.5 Checkpoint - Ensure all tests pass
    - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP.
- Each task references specific requirements for traceability.
- Property tests validate the 38 correctness properties from the design, one test file per property.
- Requirements 13 (familIA_Assistant) is intentionally not implemented in this version.
- Manual steps for the user after implementation: run `myagent host init`, `ssh-setup`, `mcp-key-setup`, `install-profile`, and `repo-setup`, and confirm the Existing_Backup includes the paths printed by `doctor`.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["2.1"] },
    { "id": 3, "tasks": ["2.2", "2.3"] },
    { "id": 4, "tasks": ["2.4", "2.5", "2.6", "2.7", "3.1"] },
    { "id": 5, "tasks": ["3.2", "3.3", "3.4", "3.5", "3.6", "4.1"] },
    { "id": 6, "tasks": ["4.2", "4.3", "4.4", "4.5", "4.6"] },
    { "id": 7, "tasks": ["5"] },
    { "id": 8, "tasks": ["6.1", "7.1"] },
    { "id": 9, "tasks": ["6.2", "6.3", "6.4", "7.2", "7.3", "7.4"] },
    { "id": 10, "tasks": ["6.5", "6.6", "6.7", "6.8", "6.9", "7.5", "7.6", "7.7", "7.8", "7.9", "7.10", "7.11", "7.12", "7.13", "7.14"] },
    { "id": 11, "tasks": ["8"] },
    { "id": 12, "tasks": ["9.1", "10.1", "11.1", "11.3"] },
    { "id": 13, "tasks": ["9.2", "9.3", "9.4", "9.5", "9.6", "9.7", "9.8", "10.2", "10.3", "10.4", "11.2", "11.4"] },
    { "id": 14, "tasks": ["12"] },
    { "id": 15, "tasks": ["13.1"] },
    { "id": 16, "tasks": ["13.2"] },
    { "id": 17, "tasks": ["13.3"] },
    { "id": 18, "tasks": ["13.4", "14.1"] },
    { "id": 19, "tasks": ["15"] },
    { "id": 20, "tasks": ["16.1", "16.3"] },
    { "id": 21, "tasks": ["16.2"] },
    { "id": 22, "tasks": ["16.4"] },
    { "id": 23, "tasks": ["16.5"] }
  ]
}
```
