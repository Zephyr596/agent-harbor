# Architecture rules

> Translated from [ARCHITECTURE.md](ARCHITECTURE.md) (source SHA-256 `b828bc30aad5039f`). The Chinese version is authoritative; if they differ, follow it.

The managed object is a **workspace**, not a whole machine. By default the product gives the user a usable graphical environment; the lightweight work happens behind the scenes. The table below lists review criteria for changes; it does not mean every target platform is already available.

| Constraint | Designs to reject |
| --- | --- |
| Browser first | Removing the full desktop, input methods, file round trips or reconnect to save memory; forcing everyday users to use a terminal or install a dedicated display client. A management page cannot replace the work desktop. |
| Chrome inside the workspace is required | The host browser only enters the workspace; it cannot replace the internal Chrome. A complete delivery must provide a startable, separate Chrome so the user can verify email and sign in. It may start on demand and need not stay resident, and windows the user opened are never closed automatically. Copying host browser data, reading email verification codes, or authorizing on the user's behalf is forbidden. |
| Local first, remote by explicit choice | Making a server, SSH, Tailscale, tunneling or a public port a prerequisite for local use. Mac and Windows are accepted separately; remote deployment is never a silent fallback. |
| Workspace separate from runtime | Binding apps, network and user data to one VM image. Prefer reusing existing container environments; do not create a dedicated VM per workspace by default. Do not claim containers are equivalent to VMs. |
| Disconnect is not stop | Closing the page only disconnects the display. With nobody watching, encoding and audio costs may be reduced, but apps must not be killed, sessions cleared or tasks stopped because of a disconnect. An explicit stop keeps data; host sleep or shutdown is not a guarantee that work continues in the background. |
| Independent egress, fail closed | A direct host mode, direct DNS fallback, or automatic downgrade after proxy failure are forbidden. Isolation holds during startup, rebuild and recovery. Management access is separate from app egress; independent configuration does not promise an exclusive or fixed public IP. |
| Least privilege | The desktop is published only on loopback; currently the firewall network namespace is shared, desktop sudo is disabled, and NoNewPrivs is kept. Privileged containers, SYS_ADMIN, host networking, disabled security profiles, a mounted Docker socket or host keys are forbidden. The browser and desktop must not run host management commands directly. |
| Humans and agents use the same operations | The UI, CLI and job API reuse the same restricted operations and provide machine-readable status, progress, errors and recovery hints. Secrets never go into arguments, logs or deliverables. Changing the system, overwriting data, or enabling external access requires explicit authorization first. |
| Recoverable data, verifiable artifacts | Images, apps, architectures and digests are pinned. Backup and restore paths are verified before updates; missing packages are not solved by switching to floating versions; uninstall never implicitly deletes data. |
| Lightweight must be measured | Image size, container limits or a single idle reading are not memory measurements. Report the increment on an existing runtime and the total cost from a clean device separately, including VM, emulation, management and browser impact. Targets must not be met by sacrificing security or usability. |

## Boundaries and state

Browser management entry → authenticated and authorized restricted operations → host control layer → runtime adapter. Browser desktop entry → private display session → apps inside the workspace. The two paths have different privileges. The control service today is only a [local Unix socket](CONTROL.md) (Chinese) and cannot be reverse-proxied directly to a web page; a future management page needs its own identity, origin and request protections.

Display state (not connected, connected, disconnected) is recorded separately from workspace state (stopped, starting, running, faulted). Apps do not depend on the browser being online; health checks observe by default and do not restart or replay interrupted tasks. On failure, protect isolation and data first, then report recovery options.

## Review threshold

Before changing the default backend, widening privileges, adding resident components or changing data formats, record alternatives, a same-scenario baseline, user impact, failure paths, rollback and unverified items. Changes to security boundaries must not be merged as performance optimizations. A new platform must pass the corresponding acceptance in the [roadmap](ROADMAP.en.md); discovering tools or starting a container is not enough to declare support.
