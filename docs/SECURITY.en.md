# Who can access the workstation

> Translated from [SECURITY.md](SECURITY.md) (source SHA-256 `18a05715fcf52ba9`). The Chinese version is authoritative; if they differ, follow it.

This is a single-user desktop. Anyone who can use its entry point may operate signed-in accounts and browse the clipboard and files. Admit only trusted devices and users; keep Docker publishing only `127.0.0.1:3001`, and do not enable Funnel. Management access and the workstation's application egress are configured separately.

The [host job API](CONTROL.md) (Chinese) is only for trusted host administrators. Its permission boundary is the local user, not a browser session. Do not share `.harbor/`, the control socket or its directory with the desktop, and do not forward the management interface through Serve or SSH. Deploy, start/stop, app changes and public probes are closed by default. Grant them item by item when needed, and exit when done.

The desktop and the proxy share a firewall network namespace; direct connections are denied by default, and DNS goes only through the proxy. The proxy is not a website allowlist. Desktop sudo is disabled and NoNewPrivs is kept; never mount the Docker socket, an SSH agent or the host HOME. The host administrator runs installation from a trusted directory and must not hand Docker privileges to an agent inside the workstation.

The [internal egress failure drill](../validation/CLEAN-HOST.md#2026-12-15-内部出口故障演练) (Chinese) covers access behavior when synthetic DNS, the proxy server and the local client are each stopped and restored. It does not mean isolation has been validated for the real internet, every app, or the whole machine during boot.

In the default Ubuntu x86_64 template, Chrome and Electron still use `--no-sandbox`. Do not mix sensitive accounts and untrusted code in the same desktop. Use a non-empty keyring password; cold-boot recovery is still unverified. Users authorize app services themselves; where a deployment runs does not imply eligibility for any service.

Keep `.env`, `.harbor/`, `config/sing-box.json`, `webtop-data/`, personal backups and logs private. Do not publish full rendered Compose files, container inspect output or account screenshots. If something leaks, restrict access immediately, revoke the affected sessions and rotate keys. See [security boundaries and migration](REPRODUCE.md#11-安全边界与明确未解决项) (Chinese).
