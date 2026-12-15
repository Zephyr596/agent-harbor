# Agent Harbor deployment entry

On Windows, follow [preparation and diagnostics only](docs/WINDOWS.md). Never deploy through the default WSL distribution or substitute a remote host.

Read [AGENT-USE.md](AGENT-USE.md) before installation. Confirm the host, directory and authorization before host checks and any changes. From trusted sources run `python3 tools/probe_host.py`. The default installer requires a new Ubuntu 24.04 x86_64 CPU host; start with `./harbor doctor --static --json`. Only with explicit opt-in on Apple Silicon, follow the separate [Mac experiment](docs/NATIVE-ARM64.md) instead. Have the operator enter secrets locally. Never expose Docker, SSH credentials or public desktop ports. Do not perform unattended migration, restart, fault injection or Tailscale changes.

[Command contract](AGENT-USE.md) · [Validation gates](validation/CLEAN-HOST.md) · [Limits](docs/SECURITY.md)
