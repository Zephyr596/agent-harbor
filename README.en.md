# Agent Harbor

**A lightweight, independent, persistent open-source AI workspace.** Use an isolated graphical AI environment on your own computer through the browser, without learning Docker, Linux or server operations. Local Mac and Windows first; server deployment is an advanced option. Bring your own proxy: traffic never falls back to a direct connection. See the [product definition](docs/PRODUCT.md) (Chinese) and [acceptance guide](docs/ACCEPTANCE.md).

[中文](README.md) · [Installation](docs/INSTALL.md) · [Agent instructions](AGENT-USE.md) · [Validation evidence](validation/DELIVERY-VALIDATION.md)

Run a personal open-source AI workspace in your browser. Upload files, use Chrome inside the workspace for email verification, and optionally run Claude tools. Bring your own accounts and independent Shadowsocks-2022 IPv4 TCP proxy. The local Mac experiment needs no remote server or inbound tunnel.

**Experimental, single-user software.** The full installation has not been replayed on a second clean host. The Ubuntu x86_64 template runs Chromium and Electron without their process sandbox. Cold-boot keyring recovery, Windows client behavior and Cowork are unverified. This is not a hosted service or account provider.

## First installation

For a read-only first-use check from trusted sources, run `python3 -IBS tools/probe_host.py --local --folder DIRECTORY` on Apple Silicon or `py -3 -IBS tools/probe_host.py --local --folder DIRECTORY` on Windows x64. Use a dedicated local bundle folder outside the source tree. Omit `--folder` to list host prerequisites only; `bundle_not_selected` is expected. This checks neither guest readiness nor proxy access and never starts a deployment.

On Windows x64, double-click `Harbor.cmd` in the verified source ZIP's extracted folder or repository. The [Windows launcher](docs/WINDOWS.md) needs 64-bit Python 3.10+ with Tk. Preparing an amd64 bundle does not require WSL. Desktop sessions need the dedicated `AgentHarbor-Lab` WSL 2 distribution; after separate consent the launcher's **Prepare dedicated environment** creates it from the pinned official Ubuntu 24.04 WSL image and a fixed Ubuntu package snapshot (Docker, Compose, Python, curl, non-root user, no Windows mounts or interop). The two-minute preview discards files. Separate offline and connected workspaces keep files and desktop settings inside the guest across sessions. The connected experiment requires your independent Shadowsocks-2022 proxy, explicit network checks and Chrome inside the workspace. Windows hardware validation is pending; do not sign in.

Apple Silicon users can opt into a separate [local Mac experiment](docs/NATIVE-ARM64.md) with a dedicated Linux guest and an independent proxy. Double-click `mac/Harbor.command` to download or verify the ARM64 bundle and create a workspace. Use `mac/Harbor.command diagnose` for a redacted snapshot. For offline checks on a preparation host, run `python3 tools/bundle_check.py --arch arm64 DIRECTORY`. Windows execution remains on the [roadmap](docs/ROADMAP.md). The following instructions and limitations refer to the default Ubuntu deployment.

For automation, see the optional [host-only job API](docs/CONTROL.md). It uses a private Unix socket, not a web port. Changes and public probes require explicit operator opt-in. Never mount the socket into the desktop.

1. Use a clean Ubuntu 24.04 x86_64 CPU host with Python 3, Docker Engine and Compose, at least 10 GiB free for the installer check, and your own Shadowsocks-2022 IPv4 TCP endpoint. SSH-only access does not require Tailscale. Allow extra space for applications. The Mac is a client, not the installation target.
2. On that host, as the host administrator, run:

```sh
git clone https://github.com/Zephyr596/agent-harbor.git
cd agent-harbor
./harbor doctor --static
sudo -v
./harbor doctor
./harbor install
```

The Chinese prompts ask for proxy IPv4, port, hidden Base64 key (16 decoded bytes), tunneled DNS address and port, display timezone, optional expected public IPv4 and non-root desktop UID/GID. Keep the local account IDs. Never paste a secret into chat. After an interrupted pull, check `./harbor status` and retry `./harbor install` without replacing your files.

   If registries are unreachable, run `python3 tools/fetch_images.py ~/harbor-images` on a connected machine using the same release, transfer that directory, and use `./harbor install --offline ~/harbor-images` instead. Use Docker's containerd image store. Once the desktop is ready, run `./harbor app install-chrome --offline ~/harbor-images` for the bundled Chrome layer. Other apps still require downloads.

   A complete workspace requires Chrome inside the desktop. For online setup use `./harbor app install-chrome`. Open it, review first-run terms yourself and run `./harbor app browser-check`. A window check cannot prove email verification or sign-in.

3. Have the administrator authorize a private [Tailscale Serve route](docs/REPRODUCE.md#5-tailscale持久-https-入口) to the loopback backend. Never enable Funnel. Open the node's HTTPS URL, expand Harbor in the sidebar and install the desired apps. Run `./harbor doctor --runtime` only with permission for a public IP lookup and a direct TCP denial probe. Verify file transfer and reconnection manually.

Use `./harbor app status` to check applications. Save work before `./harbor stop`. Use `./harbor backup /absolute/new-directory` while stopped, then `./harbor start` to resume. Backups contain unencrypted credentials. `./harbor restore /absolute/backup /absolute/new-deployment` restores into a separate directory with the same template version, without starting services. See [backup and rollback](docs/BACKUP.md), [alpha packaging](docs/RELEASE.md), [security](docs/SECURITY.md), [recovery](docs/TROUBLESHOOTING.md), [architecture](docs/REPRODUCE.md), [contributing](CONTRIBUTING.md) and [third-party notices](THIRD_PARTY_NOTICES.md). Original code and documentation: [MIT](LICENSE).
