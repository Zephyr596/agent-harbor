# Agent Harbor product definition

> Translated from [PRODUCT.md](PRODUCT.md) (source SHA-256 `fd35fac4361da655`). The Chinese version is authoritative; if they differ, follow it.

> This is Agent Harbor's **single product definition**, combining the original private plan with the consensus reached in later discussion. It answers who it is for, what it does and does not do, and what counts as done. Design constraints that must not be broken are in the [architecture rules](ARCHITECTURE.en.md), the order of work is in the [roadmap](ROADMAP.en.md), and per-platform acceptance is in the [acceptance guide](ACCEPTANCE.md) (Chinese). Where they conflict, the architecture rules win, and this document is revised.

## One-line positioning

**Agent Harbor is a lightweight, independent, persistent open-source AI workspace.** On their own computer, through a browser, users get an isolated graphical AI environment without having to learn Docker, Linux or server operations.

It works like a harbor: AI apps, with their accounts, files and network, are moored in the workspace, apart from the everyday computer. Users can step in from a browser at any time, and when they close the page the work stays where it was.

## Who it is for

| User | Typical need | What Agent Harbor offers |
| --- | --- | --- |
| Non-technical individuals (operations, writing, research, students) | Use Claude and other AI tools reliably without dealing with servers, VMs or proxy rules | Double-click a launcher, enter your own proxy in a wizard, and get a complete AI desktop in the browser |
| Users who need account isolation | Keep AI apps' sign-in state and browser data apart from their everyday computer | A separate Chrome and separate account state in the workspace; host browser data is never copied |
| Independent developers | Let Claude Code / Desktop run long tasks in a controlled environment | Persistent project folder, dev tools, sessions that survive disconnects |
| Agents with no project context | Install, diagnose and recover on a user's behalf | Public docs, JSON commands, machine-readable errors and recovery hints (see [agent instructions](../AGENT-USE.en.md)) |

The current boundary is **a single trusted user**: one workspace serves one person; it is not a multi-tenant platform.

## Core principles

| Principle | Meaning | In the product |
| --- | --- | --- |
| **Local first** | Mac and Windows are first-class; server deployment is the advanced option | The home page offers Mac / Windows local launchers by device; a dedicated Ubuntu host is listed as advanced. Remote access must be an explicit choice, never a silent fallback |
| **Lightweight first** | The managed object is a workspace, not a whole machine; it must not turn into a generic VM manager or another Cage | Reuse existing container environments (Colima, WSL2, Docker), with one dedicated guest hosting the workspace; resource costs are published only after measurement |
| **Independent network** | Users bring their own egress proxy; there is no direct host mode | App traffic can leave only through the user's proxy; DNS goes through the tunnel; if the proxy fails, traffic is blocked, never sent directly |
| **Full graphical environment** | Keep the browser desktop and the Chrome inside the workspace | Users complete email verification, OAuth redirects and agent sign-in in the internal Chrome; the host browser is only a window |
| **Persistence** | Account state, work files and environment configuration are kept | Closing the page ≠ stopping; stopping ≠ deleting; back up before upgrades; uninstall never silently deletes data |
| **Agent native** | Agents with no project background can deploy, diagnose and recover | Every operation has JSON output, stable error codes and next-step hints; secrets never appear in arguments or logs |
| **Open source first** | Close the open-source product loop before considering commercialization | MIT license; no selling accounts or proxies, no hosting user data; any commercialization must not weaken these principles |

## Product shape

A workspace has five parts:

1. **Browser desktop**: a Linux graphical desktop based on Webtop / Selkies, with Chinese input methods, long-text clipboard, Mac trackpad scrolling, dynamic resolution and reconnect.
2. **Internal Chrome**: a separate, pinned Chrome inside the workspace for email verification and account sign-in. A complete delivery must include it.
3. **Optional AI apps**: Claude Desktop (official Linux beta), Claude Code CLI, and persistent dev tools such as Python / Node.
4. **Files and notifications**: "My files" upload and download in the browser; desktop notifications forwarded as browser notifications.
5. **Independent egress**: two modes. `direct` (the default for new installs) uses the host's connection, allows public IPv4 TCP only, and rejects the LAN, the host and other private addresses. `shadowsocks` leaves only through the user's own Shadowsocks-2022 / IPv4 TCP proxy, with DNS through the tunnel, and fails closed. Three containers share a firewall network namespace.

The host side has only a **launcher**: it detects, prepares, starts, stops, diagnoses and opens the browser entry point. It is not a second desktop and not a proxy client.

### Three entry points

| Device | Entry | How it runs | Status |
| --- | --- | --- | --- |
| Apple Silicon Mac | Double-click `mac/Harbor.command` (or a locally built `Agent Harbor.app`) | Dedicated Colima ARM64 Linux guest | Local experiment; real account and network acceptance pending |
| Windows 10/11 x64 | Double-click `Harbor.cmd` | Dedicated WSL2 distribution `AgentHarbor-Lab` | Experimental; the launcher can prepare the dedicated environment; hardware acceptance pending |
| Ubuntu 24.04 x86_64 | `./harbor doctor` → `./harbor install` | Docker Compose on a dedicated host | Default reference implementation; advanced option for always-on and cross-device access |

## User journey (target experience)

1. **Get it**: download the trusted source bundle for the platform from the project site and check its SHA-256.
2. **Prepare**: double-click the launcher. It checks dependencies and space, downloads pinned offline bundles as needed, and explains what each step changes before waiting for confirmation.
3. **Configure egress**: enter your own proxy settings in a native system dialog. The key never enters the browser, chat, logs or command-line arguments.
4. **Enter the workspace**: the launcher opens the local browser entry. In the desktop, the user opens the internal Chrome, completes email verification and account sign-in, then installs or opens Claude.
5. **Daily use**: upload files, run tasks, close the page. Next time, double-clicking the launcher brings back the desktop as it was.

Target metrics ([roadmap](ROADMAP.en.md) step 7): understand the product in 30 seconds, no more than 5 active steps, self-service success of at least 80%. These are goals, not results.

## Capability boundaries

**Provided**

- An isolated graphical browser workspace and Chrome inside it.
- Fail-closed independent egress, tunneled DNS, egress checks.
- Persistent project folder, app layers and keyring; offline backup and restore.
- Local launchers, redacted diagnostics, a JSON CLI and a restricted host job API.
- Offline bundle preparation and verification: all images and apps pinned by digest.

**Not provided (explicitly refused)**

- Accounts, subscriptions, model APIs or proxy servers; no identity verification on the user's behalf, no reading verification codes.
- A direct host mode, direct DNS fallback, or automatic downgrade after proxy failure.
- A generic VM manager, generic proxy client (subscription management, routing rules), chat client, or multi-tenant platform.
- Copying host browser data, or importing the host's Claude login or SSH keys.
- Promises such as "guaranteed not to be restricted by platforms": an egress check reflects only that one sample.

## How it differs from other approaches

| | Cloud desktop / remote Mac | Mirror sites / API relays | Local proxy tools | VM workbench | **Agent Harbor** |
| --- | --- | --- | --- | --- | --- |
| Where it runs | Someone else's machine | Someone else's server | Your computer (mixed with daily use) | Your computer, full virtualization | Your computer, a lightweight dedicated guest |
| Accounts and conversations | Stored on their machine | Readable by them | Mixed with personal data | Isolated | Isolated, only in your workspace |
| GUI and sign-in | Through a remote viewer | None | Host browser | Full | Full browser desktop + internal Chrome |
| When the network fails | Up to the provider | — | Often falls back to direct | Depends on setup | Blocked, no fallback |
| Cost | Monthly fee | Pay per use | Low | Higher (VM resources) | Low; resources published after measurement |

Compared by category of approach, not by specific product. Agent Harbor's trade-off: **lighter than full virtualization, more isolated than installing on the host, more controllable than a cloud desktop.**

## Success criterion: L3

The near-term milestone **L3**: an agent with no private project context can, using only the public deliverables, detect, authorize, install, accept, diagnose and recover on supported devices. Each platform records pass, fail and unverified separately; an experimental platform must not be labeled "officially supported" without hardware acceptance. Steps are in the [acceptance guide](ACCEPTANCE.md) (Chinese).

## Current evidence (as of 2026-12-15)

The management window and redacted diagnostics ship with the source. The table separates **existing evidence** from what **cannot be promised yet**; full records are in [validation/](../validation/DELIVERY-VALIDATION.md) (Chinese).

| Capability | Existing evidence | Not yet promised |
| --- | --- | --- |
| Host and install | [Pinned template and isolated startup](../validation/DELIVERY-VALIDATION.md), [offline install and service stop/start on a separate Ubuntu CPU host](../validation/CLEAN-HOST.md) | Full connected acceptance, power-loss reboot and unattended recovery |
| Mac local | [Native ARM64 experiment](NATIVE-ARM64.en.md): offline deploy, desktop reconnect, Chrome terms prompt, Claude main window, keyring, offline backup; [measured scope](../validation/APPLE-SILICON.md) | Chrome page rendering, real egress, OAuth callbacks and sign-in persistence |
| Windows local | [Launcher window and diagnostics](WINDOWS.en.md), offline bundle, dedicated WSL environment checks and preparation, temporary desktop, offline and connected workspaces | Any result on real Windows hardware; sleep/resume, Chrome sign-in |
| Files and notifications | [Upload/download and online notifications on the source machine](../validation/files-notifications.json) | Offline push, automatic backup |
| Remote access | Private Tailscale HTTPS or SSH; [Mac operation records](../CURRENT-ENVIRONMENT.md) | Windows input, clipboard and file round trips |
| Apps | Internal Chrome can be [installed offline](INSTALL.md#离线镜像安装); Claude Desktop and Code CLI optional; [source-machine upgrade](CLAUDE-UPDATES.md), [offline app-layer rollback](BACKUP.md) tested with synthetic data | Email authorization on a new machine, Cowork, keyring unlock after a full cold boot, rollback of real user apps |
| Network | Direct or Shadowsocks-2022, IPv4 TCP only; in proxy mode DNS goes through the tunnel; [egress failure drill](../validation/CLEAN-HOST.md#2026-12-15-内部出口故障演练) | Arbitrary protocols, every cold-boot race, service availability |
| Isolation | Single-user desktop, restricted network, desktop sudo disabled | VM-level isolation, multi-tenancy, Chromium/Electron process sandbox (`--no-sandbox` is still a known gap) |

Linked platform guides and validation records are in Chinese.

## Commercialization stance

The open-source loop (anyone can install and accept from the public repository on their own device) comes before commercialization. Any future paid service (for example signed installers or hosted updates) must: never handle users' accounts, conversations or keys; never offer a direct host or downgrade mode; and never weaken the open-source version because of a commercial one.

## Document map

| Document | Question it answers |
| --- | --- |
| This file | What it is, who it is for, what it does and does not do |
| [Architecture rules](ARCHITECTURE.en.md) | Which designs must be rejected |
| [Roadmap](ROADMAP.en.md) | What comes first, and what evidence moves work to the next step |
| [Acceptance guide](ACCEPTANCE.md) (Chinese) | How the maintainer accepts each item on Mac, Windows and Ubuntu |
| [Install](INSTALL.md) · [Mac](NATIVE-ARM64.en.md) · [Windows](WINDOWS.en.md) | Full steps for each platform |
| [Security](SECURITY.en.md) | Access and credential boundaries |
| [Agent instructions](../AGENT-USE.en.md) | How agents operate it safely on a user's behalf |
