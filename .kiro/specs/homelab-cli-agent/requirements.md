# Requirements Document

## Introduction

The Homelab CLI Agent (also called MyLocalAgent) extends the existing `myagent-local` Python command line agent (Ollama-based, with tools `bash_exec`, `file_read`, `file_write`, `list_dir`, `rag_search`). It runs on the user's BMAX B9 workstation (KDE Neon) and helps with coding tasks and with Linux deployment and configuration, both on the workstation and on every Raspberry Pi in the local network. The agent reaches the Raspberry Pis over SSH with key-based authentication, so no password is typed.

The agent is also an MCP client. The MCP server `familia-mcp` (project `home-mcp`) runs on `mcpserver.local` and speaks MCP over STDIO. It is not a network service. The agent starts it through SSH with a dedicated, restricted key whose `authorized_keys` entry forces the `familia-mcp` command, so the key gives no shell. The shell-capable admin key is never used for MCP.

The feature also covers privacy. The code lives in the public-facing `llm` GitHub repository, so passwords, IP addresses, tokens, and private data must never be committed. The repository follows the user's existing convention: `*.example` templates are tracked, real files are git-ignored, and secrets are copied over `scp` and never committed. Real configuration lives in one private directory outside git. A backup of `pidata.local` already exists and works; this feature does not build, schedule, encrypt, or restore backups. It only places its private files where the existing backup can pick them up and documents which paths that backup must include.

A global Kiro steering file in `~/.kiro/steering` records the user's profile and rules for all projects. Extended private documentation lives in the `homelab` folder of the user's NextCloudPi instance.

## Glossary

- **Agent**: The `myagent` command line program in `myagent-local`, including its LLM loop and tools.
- **Workstation**: The user's BMAX B9 computer running KDE Neon, where the Agent runs.
- **Pi_Host**: A Raspberry Pi in the user's local network, identified by a `.local` hostname such as `mcpserver.local` or `pidata.local`.
- **Role_Tag**: A label on a Pi_Host describing its purpose. Initial values are `mcp`, `backup-data`, `nextcloud`, `monitoring`, and `voice`.
- **Host_Inventory**: A private file inside the Private_Config_Dir listing each Pi_Host with alias, `.local` hostname, SSH user, Role_Tag, and a deployment-allowed flag.
- **Private_Config_Dir**: One directory on the Workstation, outside any git repository, holding all real configuration created by this feature: Host_Inventory, `.env`, MCP_Settings_File, SSH config fragments, and audit log configuration.
- **Existing_Backup**: The backup of the user's private files to `pidata.local` that already exists and is operated by the user outside this feature.
- **SSH_Provisioner**: The Agent component (script or command) that creates SSH keys and SSH configuration and installs public keys on Pi_Hosts.
- **Admin_Key**: The Ed25519 key pair generated on the Workstation for shell access to Pi_Hosts.
- **MCP_Key**: A separate Ed25519 key pair used only to start MCP servers over SSH. The MCP_Key is distinct from the Admin_Key.
- **Forced_Command_Entry**: The `authorized_keys` line for the MCP_Key on the MCP host, starting with `restrict,command="<path to familia-mcp>"`, which allows no shell and no port forwarding.
- **Pinned_Known_Hosts**: A known_hosts file dedicated to one MCP host, used with strict host key checking.
- **Remote_Exec_Tool**: The Agent tool that runs a shell command on a named Pi_Host over SSH.
- **MCP_Client**: The Agent component that starts MCP servers over SSH STDIO and exposes their tools to the LLM.
- **MCP_Settings_File**: A private, git-ignored file in the Private_Config_Dir listing MCP server entries (alias, command template, MCP_Key path, Pinned_Known_Hosts path, SSH user). A tracked `mcp_servers.example.yml` documents the format.
- **Internal_Confirm_Tool**: An MCP tool whose name ends in `_confirm_action` (for example `ha_confirm_action` and `nc_confirm_action`), used by the MCP server to confirm parked actions.
- **Parked_Action**: An MCP action that the MCP server holds until the human user explicitly confirms it.
- **Confirmation_Prompt**: An interactive terminal prompt asking the user to approve or reject an action before it runs.
- **Destructive_Command**: A shell command that deletes data, overwrites files or disks, changes partitions, reboots or powers off a machine, or changes firewall, user, or SSH settings.
- **Secret_Scanner**: A pre-commit check that rejects commits containing passwords, tokens, private keys, MAC addresses, or IPv4 addresses.
- **Global_Steering_File**: The Kiro steering file at `~/.kiro/steering/` holding the user's profile and rules.
- **Homelab_Notes**: The `homelab` folder in the user's NextCloudPi instance containing extended private documentation.
- **Deployment_Plan**: A list of the steps the Agent intends to run on a Pi_Host, shown to the user before any change.
- **familIA_Assistant**: The user's private cloud assistant on AWS, reachable through its `POST /ask` endpoint.

## Requirements

### Requirement 1: Local Coding Assistance

**User Story:** As a developer, I want the Agent to help me with coding tasks on my Workstation, so that I can complete programming work from the command line.

#### Acceptance Criteria

1. WHEN the user submits a coding request, THE Agent SHALL send the request to the configured Ollama model and display the response in the terminal.
2. WHEN the LLM requests a file or directory operation, THE Agent SHALL execute it through the `file_read`, `file_write`, or `list_dir` tool and return the result to the LLM.
3. WHEN the LLM requests a local shell command, THE Agent SHALL execute it through the `bash_exec` tool and return its output and exit code to the LLM.
4. WHILE the Agent runs in safe mode, THE Agent SHALL display a Confirmation_Prompt before each `bash_exec`, `file_write`, and Remote_Exec_Tool invocation.
5. IF a tool invocation fails, THEN THE Agent SHALL return the error message to the LLM and continue the session.

### Requirement 2: Private Host Inventory

**User Story:** As a homelab owner, I want to maintain a private list of my Raspberry Pis with their roles, so that the Agent knows which hosts it can manage without exposing them in git.

#### Acceptance Criteria

1. THE Agent SHALL read Pi_Host definitions from the Host_Inventory located in the Private_Config_Dir.
2. THE Host_Inventory SHALL record for each Pi_Host an alias, a `.local` hostname, an SSH user, a Role_Tag, and a flag stating whether the Pi_Host is allowed for deployments.
3. THE repository SHALL provide a `hosts.example.yml` template seeded with the placeholder aliases `mcpserver`, `pidata`, `nextcloudpi`, `pimonitor`, and `openvoice`, with Role_Tags `mcp`, `backup-data`, `nextcloud`, `monitoring`, and `voice` respectively, and with placeholder SSH users.
4. WHEN the user requests host discovery, THE SSH_Provisioner SHALL scan the local network for hosts answering on SSH port 22 and list the discovered hostnames.
5. WHEN the user selects a discovered host, THE SSH_Provisioner SHALL add the host to the Host_Inventory.
6. IF the Host_Inventory file is missing, THEN THE Agent SHALL display a message naming the expected file path pattern and the command that creates it.
7. THE Agent SHALL refer to Pi_Hosts by alias in all tool calls and LLM prompts.
8. WHEN the user refers to a Pi_Host by role, such as "the monitoring Pi", THE Agent SHALL resolve the reference through the Role_Tag.
9. IF a Role_Tag matches more than one Pi_Host, THEN THE Agent SHALL ask the user to choose among the matching aliases.
10. IF a deployment targets a Pi_Host whose deployment-allowed flag is false, THEN THE Agent SHALL refuse the deployment and name the flag in the message.

### Requirement 3: Key-Based SSH Provisioning

**User Story:** As a homelab owner, I want key-based SSH access from my Workstation to every Raspberry Pi, with separate identities for administration and for MCP, so that the Agent connects without a password and the MCP key cannot open a shell.

#### Acceptance Criteria

1. WHEN the user runs the SSH setup command and no Admin_Key exists, THE SSH_Provisioner SHALL generate an Ed25519 Admin_Key protected by a passphrase and store it under `~/.ssh` with permissions 600.
2. WHEN the user runs the SSH setup command for a Pi_Host, THE SSH_Provisioner SHALL install the Admin_Key public key in the Pi_Host `authorized_keys` file using a one-time password entered interactively by the user.
3. WHEN the public key is installed, THE SSH_Provisioner SHALL write a `Host` entry for the Pi_Host alias into `~/.ssh/config` and keep every existing entry unchanged.
4. WHEN the SSH setup for a Pi_Host completes, THE SSH_Provisioner SHALL verify access by running a no-op command over SSH with password authentication disabled and report success or failure.
5. WHERE the user chooses to harden a Pi_Host, THE SSH_Provisioner SHALL disable SSH password authentication on that Pi_Host after a verified key login and after a Confirmation_Prompt.
6. WHEN the SSH setup command is run again for a Pi_Host that already has the public key installed, THE SSH_Provisioner SHALL leave `authorized_keys` and `~/.ssh/config` without duplicate entries.
7. THE SSH_Provisioner SHALL NOT write, log, or store any password.
8. WHERE an ssh-agent is running on the Workstation, THE SSH_Provisioner SHALL add the Admin_Key to the ssh-agent so that the user enters the passphrase once per session.
9. WHEN the user runs the MCP key setup command, THE SSH_Provisioner SHALL generate an Ed25519 MCP_Key that differs from the Admin_Key and store it under `~/.ssh` with permissions 600.
10. WHEN the user confirms the MCP key installation, THE SSH_Provisioner SHALL install the MCP_Key public key on the MCP host only as a Forced_Command_Entry that begins with `restrict,command="` followed by the configured MCP server command.
11. THE SSH_Provisioner SHALL NOT install the Admin_Key public key under a Forced_Command_Entry, and SHALL NOT install the MCP_Key public key without one.
12. THE Agent SHALL NOT use the Admin_Key for MCP connections and SHALL NOT use the MCP_Key for Remote_Exec_Tool calls.
13. WHEN the MCP key setup completes, THE SSH_Provisioner SHALL record the MCP host key in a Pinned_Known_Hosts file for that host after the user confirms the displayed fingerprint.

### Requirement 4: Transparent Remote Execution

**User Story:** As a user, I want the LLM to run commands on any Raspberry Pi transparently, so that I can deploy and configure systems without manual SSH steps.

#### Acceptance Criteria

1. WHEN the LLM calls the Remote_Exec_Tool with a Pi_Host alias and a command, THE Remote_Exec_Tool SHALL run the command on that Pi_Host over SSH using the Admin_Key and return the output and exit code.
2. IF the alias is not present in the Host_Inventory, THEN THE Remote_Exec_Tool SHALL return an error listing the known aliases.
3. IF the SSH connection fails or times out after 15 seconds, THEN THE Remote_Exec_Tool SHALL return the failure reason to the LLM.
4. IF a command runs longer than 120 seconds, THEN THE Remote_Exec_Tool SHALL terminate the command and return a timeout error.
5. WHEN the LLM requests a file transfer between the Workstation and a Pi_Host, THE Agent SHALL perform the transfer over SSH and report the result.
6. THE Remote_Exec_Tool SHALL pass the SSH option that disables password prompts so that no invocation blocks waiting for a password.
7. WHEN the LLM calls the Remote_Exec_Tool, THE Agent SHALL display the Pi_Host alias and the command in the terminal before execution.

### Requirement 5: MCP Client over SSH STDIO

**User Story:** As a user, I want the Agent to use the `familia-mcp` server on `mcpserver.local` through a restricted SSH identity, so that the LLM can use my home tools without opening a network port or a shell.

#### Acceptance Criteria

1. THE MCP_Client SHALL start each MCP server as an SSH child process that communicates over STDIO and SHALL NOT use HTTP or a TCP listener.
2. THE MCP_Client SHALL start each MCP server with the MCP_Key, the `BatchMode=yes` option, strict host key checking against the entry's Pinned_Known_Hosts file, the `ServerAliveInterval=30` option, and the SSH config file option set to none.
3. THE MCP_Settings_File SHALL define for each MCP server an alias, command template, MCP_Key path, Pinned_Known_Hosts path, and SSH user.
4. THE repository SHALL provide `mcp_servers.example.yml` with placeholder values, and THE `.gitignore` SHALL exclude the real MCP_Settings_File.
5. WHEN the Agent starts, THE MCP_Client SHALL connect to each server listed in the MCP_Settings_File and retrieve the server's tool list.
6. WHEN the MCP_Client retrieves a tool list, THE MCP_Client SHALL expose each listed tool to the LLM with its name, description, and input schema, except every Internal_Confirm_Tool.
7. IF the LLM calls a tool that the owning server did not list, THEN THE MCP_Client SHALL reject the call and return an error naming the tool to the LLM.
8. WHEN the LLM calls an MCP tool, THE MCP_Client SHALL forward the call to the owning server and return the result to the LLM.
9. IF an MCP tool call does not return within the configured timeout, THEN THE MCP_Client SHALL cancel the call and return a timeout error to the LLM.
10. THE MCP_Client SHALL use a per-call timeout of 20 seconds by default and SHALL accept a different value from the MCP_Settings_File.
11. IF an MCP tool call fails, THEN THE MCP_Client SHALL return the error message to the LLM.
12. WHEN an MCP tool result reports a Parked_Action, THE Agent SHALL display the parked action details in the terminal and ask the user for confirmation.
13. WHEN the user confirms a Parked_Action at the terminal, THE MCP_Client SHALL call the matching Internal_Confirm_Tool.
14. THE MCP_Client SHALL NOT call an Internal_Confirm_Tool in response to a request from the LLM.
15. IF an MCP host is unreachable or fails host key verification at startup, THEN THE MCP_Client SHALL display a warning naming the server alias and continue the session without the tools of that server.
16. WHEN the user runs the list-tools command, THE Agent SHALL display every exposed MCP tool grouped by server alias.
17. WHILE the Agent runs in safe mode, THE Agent SHALL display a Confirmation_Prompt before forwarding an MCP tool call.
18. THE MCP_Client SHALL support multiple server entries in the MCP_Settings_File so that the user can add further MCP servers without code changes.

### Requirement 6: Safety and Auditing

**User Story:** As a cautious user, I want confirmation before dangerous operations, so that the LLM cannot damage my machines by mistake.

#### Acceptance Criteria

1. WHEN the LLM requests a Destructive_Command on the Workstation or any Pi_Host, THE Agent SHALL display a Confirmation_Prompt that shows the target and the full command.
2. IF the user rejects a Confirmation_Prompt, THEN THE Agent SHALL skip the command and return a rejection message to the LLM.
3. WHEN the Agent executes a local or remote command, THE Agent SHALL append the timestamp, target alias, command, and exit code to an audit log in the Private_Config_Dir.
4. THE Agent SHALL redact password and token patterns from command output before sending the output to the LLM and writing it to the audit log.
5. THE Agent SHALL enable safe mode by default and disable it only when the user passes an explicit command line option.

### Requirement 7: Git Privacy Protection

**User Story:** As a privacy-conscious user, I want the git repository to never contain passwords, IP addresses, or private data, so that publishing the code is safe.

#### Acceptance Criteria

1. THE Agent SHALL load the Host_Inventory, MCP_Settings_File, and `.env` values from the Private_Config_Dir or from environment variables.
2. THE repository SHALL track example files (`.env.example`, `hosts.example.yml`, `mcp_servers.example.yml`) with placeholder values only.
3. THE repository `.gitignore` SHALL exclude `.env`, the real Host_Inventory, the real MCP_Settings_File, the Private_Config_Dir contents, SSH private keys, and audit logs.
4. WHEN the user runs `git commit`, THE Secret_Scanner SHALL scan the staged changes and reject the commit if the changes match the pattern `AKIA[0-9A-Z]{16}`, the pattern `-----BEGIN`, the words `password` or `secret_key` with an assigned value, an IPv4 address, or a MAC address.
5. THE Secret_Scanner SHALL accept hostnames of the form `*.local` and placeholder values listed in an allow-list.
6. IF the Secret_Scanner rejects a commit, THEN THE Secret_Scanner SHALL display the file path and line number of each finding and omit the matched secret value from the output.
7. WHEN the user runs the repository setup command, THE Agent SHALL install the Secret_Scanner as a git pre-commit hook.
8. WHEN the user runs the history audit command, THE Secret_Scanner SHALL scan the full git history of the repository and report findings.
9. THE Agent SHALL use `.local` hostnames or aliases in documentation and examples instead of IP addresses.
10. THE repository SHALL NOT contain the contents of the Homelab_Notes.

### Requirement 8: Reliance on the Existing Backup

**User Story:** As a homelab owner, I want my private files kept in one directory that my existing `pidata.local` backup can pick up, so that I can recover my setup without this feature managing backups.

#### Acceptance Criteria

1. THE Agent SHALL store the Host_Inventory, `.env`, MCP_Settings_File, SSH config fragments, and audit log configuration in the Private_Config_Dir.
2. THE Agent SHALL keep the Private_Config_Dir outside every git repository.
3. THE README SHALL name the Private_Config_Dir path and list the files and paths that the Existing_Backup must include.
4. THE README SHALL state that SSH private keys are excluded from git and from the Private_Config_Dir unless the user decides otherwise.
5. WHEN the user runs the doctor command, THE Agent SHALL display the paths that the Existing_Backup must include.
6. WHEN the user runs the doctor command, THE Agent SHALL check that the Private_Config_Dir exists with permissions 700 and that each file in it has permissions 600.
7. WHERE the user configures the `pidata.local` backup location in the Private_Config_Dir, THE Agent SHALL check during the doctor command that the location is reachable.
8. THE Agent SHALL NOT create, schedule, encrypt, prune, or restore backups.

### Requirement 9: Global Kiro Steering Profile

**User Story:** As a user working on many projects, I want a global Kiro steering file describing me and my rules, so that every project follows my preferences.

#### Acceptance Criteria

1. THE Global_Steering_File SHALL be created at `~/.kiro/steering/` with inclusion mode that applies to all projects.
2. THE Global_Steering_File SHALL describe the user's environment: KDE Neon Workstation (BMAX B9), the local Raspberry Pi network with the aliases and Role_Tags from the Host_Inventory example, `mcpserver.local`, `pidata.local`, and the NextCloudPi instance.
3. THE Global_Steering_File SHALL state that the user is Spanish-speaking, prefers responses in the language of the prompt, and works with Python, Linux, Raspberry Pi, and Terraform.
4. THE Global_Steering_File SHALL state the privacy convention: track `*.example` templates, git-ignore the real files, never commit passwords, tokens, private keys, IP addresses, or NextCloudPi note contents, copy secrets with `scp`, and allow `*.local` hostnames in tracked documents.
5. THE Global_Steering_File SHALL state that real values live in the Private_Config_Dir and that the Existing_Backup covers it.
6. THE Global_Steering_File SHALL state that extended documentation and private details are located in the `homelab` folder of the NextCloudPi instance.
7. THE Global_Steering_File SHALL NOT contain passwords, IP addresses, tokens, private keys, the user's email address, or the user's real name.
8. THE Global_Steering_File SHALL state the agent behavior rules: confirm before Destructive_Commands, use SSH aliases, use key-based authentication, and never reuse the Admin_Key for MCP.
9. WHEN the user runs the profile install command, THE Agent SHALL create `~/.kiro/steering/` if absent and write the Global_Steering_File without overwriting an existing file unless the user confirms.

### Requirement 10: Extended Documentation Reference

**User Story:** As a user, I want the Agent to know where extended documentation lives, so that it can point me to the right notes.

#### Acceptance Criteria

1. THE Agent SHALL include in its system prompt a statement that extended private documentation resides in the `homelab` folder of the NextCloudPi instance.
2. WHEN the user asks about private details not available in the repository, THE Agent SHALL direct the user to the Homelab_Notes instead of inventing values.
3. WHERE the user provides a local mount or sync path for the Homelab_Notes in the Private_Config_Dir, THE Agent SHALL read files from that path through `file_read` and `rag_search`.

### Requirement 11: Setup Documentation and Diagnostics

**User Story:** As a user, I want clear setup and documentation, so that I can reproduce the installation on a new machine.

#### Acceptance Criteria

1. THE repository SHALL include a README section describing installation, SSH setup, MCP configuration, the Existing_Backup paths, and Secret_Scanner usage using placeholder values only.
2. WHEN the user runs the doctor command, THE Agent SHALL check Ollama reachability, Admin_Key presence, MCP_Key presence and separation from the Admin_Key, Host_Inventory validity, MCP server reachability, Private_Config_Dir permissions, and Secret_Scanner hook installation, and report pass or fail for each check.
3. IF a doctor check fails, THEN THE Agent SHALL display the command that fixes the failure.

### Requirement 12: Safe Deployment and Configuration of Pi_Hosts

**User Story:** As a homelab owner, I want the Agent to deploy and configure services on my Raspberry Pis the way I do it by hand, so that changes are predictable and verified.

#### Acceptance Criteria

1. WHEN the LLM proposes a change to a Pi_Host, THE Agent SHALL display the Deployment_Plan and wait for user approval before running the first step.
2. THE Agent SHALL prefer idempotent install scripts that give the same result when run twice.
3. IF a configuration file already exists on the Pi_Host at the target path, THEN THE Agent SHALL ask the user for confirmation before overwriting the file.
4. WHEN the Agent installs a service, THE Agent SHALL run the service under a dedicated service user, install configuration files with mode 600 owned by that service user, and register the service as a systemd unit.
5. WHERE a Python service is installed, THE Agent SHALL install it in a virtual environment with hash-verified dependencies.
6. WHEN a deployment needs a secret on a Pi_Host, THE Agent SHALL transfer the secret file with `scp` and SHALL NOT echo the secret value in a command line, terminal output, LLM prompt, or audit log.
7. WHEN a deployment finishes, THE Agent SHALL run a smoke check that verifies the service state and report the result to the user.
8. IF the smoke check fails, THEN THE Agent SHALL report the failing check and the captured log excerpt to the user without applying further changes.

### Requirement 13: Optional Later familIA Assistant Access

**User Story:** As a user, I want the option to ask my familIA cloud assistant from the Agent, so that I can combine local work with my private RAG later.

#### Acceptance Criteria

1. WHERE the user configures a familIA_Assistant endpoint in the Private_Config_Dir, THE Agent SHALL send questions to its `POST /ask` endpoint and display the answer.
2. THE first version of the Agent SHALL NOT include familIA_Assistant access, and THE Agent SHALL NOT store or handle AWS credentials for this feature.
