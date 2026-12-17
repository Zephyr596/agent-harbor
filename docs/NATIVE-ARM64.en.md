# ARM64 native workspace experiment

> Translated from [NATIVE-ARM64.md](NATIVE-ARM64.md) (source SHA-256 `66610c77bb9a1b8a`). The Chinese version is authoritative; if they differ, follow it. Linked pages marked (Chinese) have no English version yet.

Use this only in a fresh, dedicated Ubuntu 24.04 ARM64 test guest. The Mac launcher runs that guest in a VM; it is not a native macOS app installer and does not change the default amd64 release path. It needs no public desktop, Tailscale or remote server. Do not test on an existing workstation, a shared host or production accounts. Verified items and limits are in the [experiment record](../validation/APPLE-SILICON.md) (Chinese).

## Mac launcher

For ordinary Apple Silicon Mac users. Requires Python 3.10+, Colima 0.10.3, the Docker CLI and the system SSH, plus at least 16 GiB of free disk beyond the offline bundle. **Apps and images can be imported offline, but Colima may still reach the network while preparing the guest system for the first time.** Use it only where you trust the Mac and Colima.

On first use, if only Colima or the Docker CLI is missing (or both), you can choose "Prepare missing tools with Homebrew". It needs an existing, trusted `/opt/homebrew/bin/brew`. It does not install Homebrew, Python or Docker Desktop for you, and starts no background services.

1. "Agree and query" lets Homebrew read package information over the Mac's network and write its cache. Only `homebrew/core` is accepted, and tools that already have an install record are not taken over. If Colima is missing but the stable version found is not 0.10.3, installation stops. Without a compatible version, use an existing dedicated compatible environment; do not force-downgrade everyday tools.
2. Check the listed tools and versions. Only "Agree and install" re-checks and asks Homebrew to install. Installing may change shared dependencies, command links and local caches. The query does not lock the package source; Homebrew performs the actual install. If you cannot accept these changes, cancel, prepare the tools by hand and refresh.
3. After installing, the launcher re-checks local dependencies and the Colima version; it does not create a guest automatically. If the result is unconfirmed, check the original process and local tools first; nothing is retried or uninstalled automatically. Querying tools, installing, downloading the offline bundle and creating the guest are each authorized separately. This path has simulated tests for query, cancel, version change and failure branches, but has not yet installed dependencies on a blank Mac.

Double-click [Harbor.command](../mac/Harbor.command). The window first checks for Python 3.10+ and the ARM64 architecture. On first use it checks tool paths, the Colima version and the space needed to create a guest. `colima_incompatible` means the version differs from the verified 0.10.3; `colima_unconfirmed` means the version query failed or timed out. Check which tools the launcher can find, and do not overwrite your everyday environment just to try it. Being able to read a version does not mean the guest or engine is ready. You can prepare files first without entering a proxy or starting the guest:

- **No offline bundle**: choose "Download or complete offline bundle", pick a separate empty folder outside the project and click "Check download size". Review the missing components and estimated download, then click "Agree and download". The full bundle is about 1.4 GB, including Chrome, Claude and the keyring dependencies. This uses the preparing machine's network, not the workspace's app egress. If interrupted, wait for the original process to end and choose the same folder again; do not mix in files for another architecture.
- **Existing offline bundle**: choose "Verify existing offline bundle" for a read-only, offline check of the complete ARM64 desktop bundle. If repository access times out, you can also [prepare and verify it](#preparation-and-startup) on another machine and copy it over.
- After verification, the current window remembers the folder; the path is not kept after closing. It is verified again right before creation. To switch folders, choose "Verify existing offline bundle" again.

1. Choose "Create workspace" and click "Run". If you have not verified a bundle yet, pick the offline bundle folder first. Then enter the proxy IPv4, TCP port and key, check the tunneled DNS, display timezone and optional expected egress IP, and click "Create and open". Cancelling the folder picker or the form creates nothing. The dedicated guest uses 3 CPUs and 4 GiB of memory, with 26 GiB system and 28 GiB data disks; actual usage may grow.
2. Later, double-click the same launcher and choose "Open browser desktop". Only then does it start the existing guest, check the desktop, connect the panel and ask the system browser to open the local address. Keep the launcher window open. After clicking "Open Claude", create or unlock the workspace keyring in the macOS password dialog, never in the web page. The desktop uses a self-signed certificate; the launcher compares the tunnel and guest certificates before opening and does not change system trust. If the certificate looks wrong, do not continue.
3. Closing the web page does not stop the workspace. The "Desktop connected" window can reopen the browser desktop after re-checking the local certificate. To free resources, save and quit apps normally, then click "Disconnect" and confirm. The launcher refuses to disconnect while app tasks are still running. After disconnecting, return to the main window and choose "Stop workspace" and confirm to shut down; data is kept. Do not delete `~/.agent-harbor-mac` or replace the guest configuration by hand.

If the default browser shows a certificate warning, close the tab instead of clicking through. In "Desktop connected" you can choose "Open desktop in a separate Chrome window". This needs Google Chrome in `/Applications`. The launcher re-checks the session and certificate, uses a temporary profile, and adds a certificate exception only for the verified public key and only for that browser process; system trust is unchanged. The exception is not limited to one address, so use the window only to view the desktop: do not browse other sites or sign in there. It is not the Chrome inside the workspace. Close the window before disconnecting; the temporary folder is cleaned up when the browser process exits, and a forced quit may leave files behind.

First-time setup uses macOS system controls and never collects keys in the browser. Only `2022-blake3-aes-128-gcm` is supported; the key is the Base64 encoding of 16 bytes. The launcher validates the configuration locally and passes it to the guest's setup over the standard input of a verified SSH session. The key is not written to launch arguments, the Mac state folder or logs. The guest still stores the proxy configuration in a private file. Do not send keys over chat.

**Optional: build a launcher without a terminal.** From the root of trusted source, run either command. The output folder must be outside the source tree; existing files with the same name are never overwritten:

```sh
python3 tools/build_mac_app.py "$HOME/Desktop"
python3 tools/build_mac_app.py "$HOME/Desktop" --dmg
```

With the DMG, open it and drag `Agent Harbor.app` into Applications before launching. The app contains a copy of the project verified at build time and uses the same Mac workspace state. Python, Colima, Docker and the offline images still have to be prepared separately. The app is not signed or notarized and is only for local testing of trusted source. First creation can take several minutes; for detailed progress, use the `.command` launcher instead, and never run both at once. Deleting the app does not stop or delete the guest.

Optional terminal commands (run from the project root):

```sh
mac/Harbor.command create --offline /absolute/path/to/arm64-bundle
mac/Harbor.command status
mac/Harbor.command resources --samples 5
mac/Harbor.command open --no-browser --port 33093
mac/Harbor.command stop
```

Running it with no arguments is the same as `mac/Harbor.command dashboard`. The `.command` launcher needs its terminal kept open, but you never type an exit command there. The window is not resident and opens no management port; refreshing does not start the guest or probe the internet. Once the desktop is ready you can choose "Check independent egress" and confirm; the result covers only that one check and is cleared on refresh. Use only "Disconnect" in the main window; do not force-quit processes.

"Copy redacted diagnostics" puts only the window's state values and busy flags on the system clipboard; nothing is uploaded. `mac/Harbor.command diagnose` prints the same JSON format, with no IPs, paths, identities, logs or credentials, and does not read account sign-in state. `unverified` covers no connection, missing dependencies or insufficient evidence; a successful command run does not mean the checks passed. Diagnostics are a snapshot: check again after network changes or waking from sleep.

To skip the main window, use `mac/Harbor.command open --setup-dialog`. Running `open` without `--setup-dialog` uses the original terminal wizard and terminal unlock. With an existing workspace, both go straight to checking and opening; they never re-collect or overwrite configuration. Install progress and exiting still happen in the launching terminal. Older guests without the password-dialog protocol need an explicit `open`; nothing migrates or falls back automatically.

`create` only creates and installs; it does not open a page. For first-time setup, `create` or `resume` with `--stdin` can read JSON from a safe pipe; see the [installation guide](INSTALL.md) (Chinese) for fields. In `status`, `vm` is the guest and `workspace` is the workspace; running services are not sign-in acceptance. `open --allow-links` explicitly enables the experiment described below.

### After an app exits

After starting Chrome or Claude from the desktop panel, read the panel's message or refresh diagnostics in the Mac main window. `last_failures` returns each app's most recent failure category, for example `{"chrome":"package","claude":"cancelled"}`. No record does not mean the launch succeeded; still check the current window and app state. See the [troubleshooting table](TROUBLESHOOTING.md#原生应用启动与退出) (Chinese).

The panel keeps at most one category each in the guest's `.harbor/last-failure-chrome` and `.harbor/last-failure-claude` (mode 0600). It stores no input, logs, URLs or exit history. It can be read after the panel reconnects, and is cleared when the next launch request for the same app is accepted. Launching directly from the command line does not update these records. If the panel exits unexpectedly or a write fails, the information may be missing or stale.

### Continuing the first install

Keep the source archive or local app used for creation. Different file manifests can be incompatible even under the same version number. First creation records a manifest digest in a private Mac folder; it does not store the offline bundle path or the key. If the launcher window closes unexpectedly, reopen the main window from the same version or run `mac/Harbor.command diagnose`. Do not create another guest.

- `busy=true`: wait. When state is unknown, identity is not established, or `installation=version_mismatch`, do not delete the state folder, copy signature files or swap the guest configuration.
- `installation=interrupted`: after confirming the original operation has ended, choose "Continue first install" and confirm. It starts the same guest if needed and verifies identity and templates. If nothing was imported yet, pick the offline bundle again; if it was, the full desktop bundle inside the guest is reused and verified. The proxy is entered again only when no `.env` exists yet; the old key is never read back to the Mac. Cancelling the form submits nothing; a guest that was woken is not shut down automatically.
- After a successful install, return to the main window, open the browser desktop yourself and check egress separately. On corrupted files, lock conflicts or permission problems, leave things as they are: do not refresh digests, overwrite with another bundle or rebuild.

Terminal equivalent: `mac/Harbor.command resume --offline /absolute/path/to/arm64-bundle`. The argument names the original offline bundle; a completed import does not overwrite the guest folder. This is not a version upgrade, takeover of an old deployment or backup restore. For an interrupted egress change, use "Restore previous egress" below; a first-install resume cannot replace it.

The launcher uses a randomly named, separate Colima profile. It does not take over the default instance, share Mac folders, or turn on automatic port forwarding or SSH agent forwarding. First trust is based on the Colima guest created on this Mac. Afterwards, a separate signing key kept inside the guest verifies a random challenge and the current SSH host key, and a dedicated trust record then checks SSH strictly. Only `127.0.0.1` is forwarded to the guest's loopback desktop. No system background service is installed. **Other local processes on the same Mac can also reach the loopback address**, so do not enable it on a shared machine.

### First start and resource checks

When creating or opening fails, the main window shows [the failure category for this run](TROUBLESHOOTING.md#mac-打开失败) (Chinese). Except for cancellation and configuration errors, when the launch result is unclear the window offers only refresh and copying redacted diagnostics. Confirm the original task has ended before refreshing; nothing is retried automatically. This category is not written to disk and does not appear in a later, separate `diagnose`.

ARM64 workspaces created by this version do not start automatically with Docker, and services that exit abnormally are not restarted by Docker. Closing the browser only disconnects; it does not stop the workspace. To continue after the guest shuts down, reopen the workspace from the main window. Apps that were running and unsaved work are not restored.

On first install, Compose waits for the firewall to become healthy. When starting an existing base again, the launcher first checks container identity, configuration and restart policy, then starts the firewall, verifies the actual loopback port, health and IPv4/IPv6 egress rules, and only then starts the proxy; it checks again before starting the desktop. A failed check stops the rest of the startup without force-stopping services that are already running. Look at `mac/Harbor.command diagnose` first, and do not start containers one by one by hand. Old guests are not upgraded just because the Mac launcher was replaced; if `explicit_start_only` fails, keep the original environment and back it up first, and do not rebuild the firewall on its own. This policy does not change the Ubuntu amd64 deployment.

The launcher considers recovery only when the identity of a guest created in this run is verified, a separate SSH or Docker check timed out, and the system init service has failed. It must re-check identity, configuration and the Docker version, and confirm there are no containers and no workspace or import staging folder. After that it restarts once, then checks identity and the runtime again. It never automatically restarts an existing workspace, retries the install or deletes data. If it still fails, leave things as they are and check `status` first.

When the desktop is ready, choose "View resource usage" in the main window or in "Desktop connected". Each manual run takes 3 samples and shows median CPU and memory, the sample peak of total container memory, and running Chrome and Claude separately. Apps starting or stopping during sampling can make that run fail. There is no continuous monitoring; refreshing clears the result, and "Copy redacted diagnostics" does not include these numbers.

You can also run `mac/Harbor.command resources --samples 5` in another terminal; it does not start a stopped guest. `workspace` covers the base and running native apps; `host` is the Linux guest, not the whole Mac. They are measured differently and must not be added together. See the [resource baseline](../validation/RESOURCES.md) (Chinese).

### Changing or restoring independent egress

Only for ARM64 experiment guests that include this feature. First save all work, quit the apps inside normally and disconnect in the main window, **keeping the guest running**. In the main window choose "Change independent egress". The form does not read the old key; prefilled port and DNS values come from the template, not the current configuration. Enter the complete new configuration and confirm; timezone and user identity stay the same.

The tool checks the workspace, apps and local images, stops and removes this group of containers, then rebuilds the firewall, proxy and desktop from the existing local images and remounts the existing data folders. It does not pull images, test the internet automatically or switch to a direct connection. **Unsaved work and processes inside the desktop are lost.** Choose "Check independent egress" separately and sign in only after it passes. If the proxy does not work, disconnect and choose "Restore previous egress", confirm, and it rebuilds and verifies again.

The guest's private file `.harbor/egress.json` holds the previous configuration and key (mode 0600, not encrypted). Do not copy, upload or edit it. Only one copy is kept; the next change overwrites it, and a successful restore removes it. This record is not a backup. In `diagnose`, `egress_change` returns only `none`, `previous` (a previous configuration exists) or `pending` (a change is unfinished). Older guests missing the field do not show the change action; do not replace guest scripts to force it on.

After an interruption or timeout, confirm the original operation has ended, then refresh. While `pending`, normal startup, sign-in and another change are blocked; choose "Restore previous egress" to roll back. If images, data, install digests or permissions look wrong, leave things as they are: do not delete the restore record or overwrite the install. Recovery from a sudden power loss of the whole machine has not been verified to work like recovery from a software interruption.

Command-line equivalents: `mac/Harbor.command change-egress --stdin --confirm` reads a single JSON object (at most 4096 bytes) from a private pipe and accepts only six string fields: `EGRESS_SERVER_IP`, `EGRESS_SERVER_PORT`, `SS_PASSWORD`, `EXPECTED_EGRESS_IP` (may be an empty string), `DNS_UPSTREAM_IP` and `DNS_UPSTREAM_PORT`. Do not put the key in arguments, shell history or chat. `mac/Harbor.command restore-egress --confirm` explicitly restores the previous configuration. Neither starts a guest that is shut down.

### Checking independent egress by hand

Keep the desktop launcher window open, then double-click [Check-Egress.command](../mac/Check-Egress.command) and type `CHECK`. The terminal equivalent is `mac/Harbor.command check-egress`, or `./harbor doctor --experimental-arm64 --egress --json` inside the guest project folder. Terminal commands run the check directly. They do not start a stopped guest and do not need Tailscale. Ordinary `open` and `status` never trigger this internet check.

After the local isolation checks pass, the desktop container asks `api.ipify.org` for its public IPv4 through the proxy; that service sees the proxy's egress IP. If `EXPECTED_EGRESS_IP` is set, it must match exactly. The check also tries a direct connection to `1.1.1.1:443`, which is expected to be blocked; this is not a fallback for when the proxy fails. Do not sign in if the check fails. A single result does not prove long-term stability, that app sign-in works, or that every network path has been verified.

This version requires the direct connection to time out and the firewall's IPv4 OUTPUT default-drop counter to increase during the test. A plain network outage, a refused connection, or a counter that cannot be read or does not increase is not evidence of success. If that address and port happen to be the configured proxy endpoint, the direct attempt is skipped and the check fails. The counter belongs to the whole network namespace and may include other processes' traffic; it is not per-packet attribution. With older guests that lack counter evidence, the new launcher does not report a pass.

With authorization you can run `mac/Harbor.command check-egress --json`. As in the window, `egress_detail` gives only a [redacted category](TROUBLESHOOTING.md#独立出口诊断) (Chinese) and returns no addresses or guest logs. Only exit code 0 with `ok=true` and `egress=passed` means this run passed. The result is not written to the workspace and does not carry over to the next refresh.

## Preparation and startup

On a machine that can download artifacts, prepare a separate offline folder with the same version of the tools as the guest. Copy only verified artifacts. The guest reads that folder read-only; workspace and app data live on the guest's private disk.

```sh
python3 tools/fetch_images.py --arch arm64 --with-claude /absolute/path/to/arm64-bundle
python3 tools/bundle_check.py --arch arm64 /absolute/path/to/arm64-bundle
```

If you use the Mac launcher, go back to the previous section from here; you do not need to run the guest install and launcher commands by hand. The commands below are for manual deployment, run as an ordinary user in the guest's project folder. They need Docker Engine 29.5.2 arm64, Compose, Python 3, curl, dpkg-deb, working AppArmor and seccomp, and temporary administrator authorization. Keep the project's existing security settings and independent proxy, and do not mount host user folders or keys. If support is missing, stop; do not switch to emulation or a remote host.

```sh
bundle=/absolute/path/to/arm64-bundle
sudo -v
./harbor doctor --experimental-arm64 --json
./harbor install --experimental-arm64 --offline "$bundle" --json
./harbor doctor --experimental-arm64 --local --json
```

The first install asks for proxy parameters in the terminal. Automation can pass configuration with `--stdin` as described in the [installation guide](INSTALL.md) (Chinese). If the install is interrupted, check `./harbor status --experimental-arm64 --json` first and confirm nothing else is running before continuing with the same folder; do not write the configuration twice. Run local diagnostics only after the desktop's first initialization finishes. A ready base does not mean the apps have started. The desktop serves HTTPS only on port 3001 of the guest's loopback address; use a trusted local loopback forward and do not open a LAN entry point.

## Apps and status

Run the launcher in a guest terminal and keep that terminal open. **Do not run it in a terminal inside the Webtop desktop.** It needs a new experiment deployment with the panel mount; old containers do not gain the mount automatically.

```sh
python3 tools/native_panel.py --offline /absolute/path/to/arm64-bundle --persistent-profile
```

1. In the desktop sidebar in your browser, expand "Harbor actions" and choose "Open Chrome" or "Open Claude". You do not need to start both apps first. For a throwaway session, end the command with `--temporary-profile` instead; no data is kept.
2. With persistent Claude, create or unlock the keyring in the **guest terminal** when prompted; never type the password into a web page. The user handles the browser's first-run terms. While waiting, the same app is not launched twice; click to switch to an existing window.
3. A browser disconnect does not close the apps. After quitting an app normally from its menu, you can open it again. When everything has quit, press Ctrl+C in the guest terminal to end the launcher before shutting down, backing up or other management tasks. If the terminal exits abnormally, check `./harbor status --experimental-arm64 --json` first and do not repeat unconfirmed requests.

On ARM64, pressing `b` after `Control+Return` runs the same launch as **Open Chrome**. Link arguments from desktop shortcuts (including `xdg-open`) and `--restore-last-session` are not supported by this entry point. Open web pages inside the workspace Chrome. Persistent mode still keeps the Chrome profile.

The launcher accepts only fixed local requests from the same UID. Webtop mounts only `.harbor/native-panel`, read-only, and receives no Docker socket, offline folder, host commands or account folders. The web page uses the panel's existing control permissions and same-origin checks, but processes in the desktop with the same UID can also request launches, so use it only on a trusted single-user desktop. Each launch re-verifies and unpacks the official package without running install scripts. The apps share the desktop's X11 trust boundary; each app has its own file folders, but they must not be treated as mutually untrusted tenants.

### Moving files between the browser and apps

New ARM64 workspaces use a fixed `/config/projects`. Upload files from Webtop's "Files → Download files" view; persistent Claude can open them from `/config/projects`. Save results to `/config/projects/Downloads`, then fetch them from `Downloads` in the web page. Persistent Chrome mounts only this shared subfolder; pick `/config/Downloads` in Chrome. Both apps can modify the shared downloads, so do not put private projects in that folder.

Temporary apps mount neither the projects nor the downloads folder; Webtop's own files are still kept. `doctor --experimental-arm64 --local --json` and `workspace_files` in app status check the desktop's and the apps' mounts respectively; neither means a real download has completed. Old experiment deployments are not migrated automatically. If a mount target already contains files or a link, shut down and back up first; do not empty folders to get past the check.

### Troubleshooting a single app

Without the panel, you can run these foreground commands separately in the guest. Do not use both launch methods for the same app at once.

```sh
python3 tools/native_session.py chrome --offline /absolute/path/to/arm64-bundle --persistent-profile
python3 tools/native_session.py claude --offline /absolute/path/to/arm64-bundle --persistent-profile
```

`--persistent-profile` uses `native-data/chrome` and `native-data/claude` under the project and imports no host configuration; `--temporary-profile` uses an in-memory folder discarded when the process exits. Exactly one of the two is required. Do not copy existing account data. Browser terms, email verification and authorization are handled by the user. Do not use real accounts until the authorization callback and real account persistence have been accepted.

### Claude's private keyring

Persistent mode uses the macOS password dialog or a guest terminal that can hide input. On first start with an empty profile folder, set and confirm a separate, non-empty password; afterwards, unlock it by hand every time a new app container is created. Do not use an account password, and do not pass the password through the command line, environment variables, scripts or chat. Keep the password safe yourself; a backup cannot replace it.

The Mac dialog is opened by the local launcher, and you should type into it only right after you clicked "Open Claude" yourself. Cancel any unexpected dialog. The password goes to this launch process through a verified, non-interactive SSH pipe; it never passes through Webtop's request or status interfaces and is not stored in the macOS keychain. Cancelling, or waiting more than five minutes, aborts this launch without falling back to terminal input. Once the panel shows the app has exited, you can click launch again.

`--with-claude` also downloads the pinned GNOME Keyring, GCR and libsecret components. For an older offline bundle, complete it first on the download machine with the same command, then import it. The launcher runs a private session bus and Secret Service only inside the Claude container, with temporary sockets in an in-memory folder. The password reaches the daemon through a standard-input pipe and is never written to Docker arguments or configuration. Before launch it checks that the default collection is locked, and it never falls back to plaintext mode after a failure. Temporary mode and the separate Chrome container do not use this keyring.

If an old profile is missing `native-data/claude/.local/share/keyrings/login.keyring`, or the file is malformed or has overly broad permissions, the launcher refuses to initialize. Keep the old folder and check your offline backup first; do not delete or reset the keyring to make the error go away. Old experiment folders have no automatic migration path. After a wrong password, check `status` to confirm no Claude is running, then open it again.

```sh
./harbor status --experimental-arm64 --json
python3 tools/native_session.py chrome --check
python3 tools/native_session.py claude --check
```

`status` queries both apps at once. `ok` only means the query succeeded. `native_apps` reports for each app `absent` (not started), `awaiting_consent` (waiting for the user to handle terms), `unverified` (not yet checked) or `ready` (window and renderer isolation passed). Persistent Claude also requires `checks.keyring_unlocked` to be true, meaning the default collection was unlocked at query time; app credentials are not read. `ready` does not mean sign-in succeeded. Omit `--json` for human-readable messages.

The read-only checks verify container ownership, the restricted network, app mounts, process policy, the i3 window and renderer processes. Chrome's first-run terms dialog is not the browser's main window, so with `first_run: true` the check is expected to fail; do not launch again. Passing does not prove the real proxy egress, sign-in or callbacks work. App containers have security policies separate from the default desktop; see the [permission notes](../validation/APPLE-SILICON.md) (Chinese).

## Optional cross-container link experiment

**Use synthetic data only, never real accounts.** Opening the desktop normally does not authorize link forwarding. Use a guest created by this version. When the desktop is ready, both apps have quit and no other launcher is busy, choose "Open desktop with link experiment this time" in the Mac main window and confirm. If already connected, save work, quit the apps and disconnect first. The authorization applies only to this connection, is not written to configuration, and does not start forwarding automatically. The terminal equivalent is `mac/Harbor.command open --allow-links`; when starting `native_panel.py` by hand you can also add `--allow-links`.

Start Chrome and Claude separately from the same browser desktop panel. Both apps must pass the `ready` check. After choosing "Start link forwarding", wait for "Link channel connected". You can also choose "Stop link forwarding" while it is being verified. The connected state only means the two handlers completed a handshake; it does not mean a link was delivered, the user authorized anything or anyone signed in. On failure, check both app windows first; links are not replayed automatically. Without the panel, once both apps are `ready` you can also run this in another guest terminal:

```sh
python3 tools/native_links.py
```

The program runs in the foreground; press Ctrl+C to stop. It pairs the two container IDs verified in this run; if either exits, check again before reconnecting. It opens no public or loopback listening port, mounts no Docker socket into the apps and does not touch the local browser. It is off by default and has no system-browser fallback. `link_handler: true` only means the read-only handler mount passed, not that the channel is connected.

- The HTTPS handler in the Claude container forwards only links under `https://claude.ai/` to the isolated Chrome. The Chrome container hands only the experimental path `claude://claude.ai/oauth/callback` to Claude. The official package declares the `claude` protocol, but **the real sign-in callback path has not been confirmed**. Do not open up other domains or protocols on this basis.
- A link is passed only as a single argument and no shell runs. The forwarding tool does not print links, but app process arguments, history or the apps' own logs may contain sensitive data. Do not paste authorization links into a command line, ticket or diagnostic report. This channel does not verify OAuth state and does not prove the user is signed in.
- If either app fails its check, confirm the reason with `./harbor status --experimental-arm64` first. The user handles first-run terms. Failed deliveries are not replayed; check the desktop first.

### Retesting links in network-disabled containers

Run this only in a separate Ubuntu ARM64 guest you are allowed to destroy, with an empty Docker engine and a trusted source folder that has **not** been installed. Use the same version of the ARM64 offline base bundle and run it as an ordinary user with Docker administration rights. No accounts or proxy are needed:

```sh
python3 -B tools/check_egress_lab.py --links-only --disposable-offline /absolute/path/to/arm64-bundle
```

This mode does not run the proxy failure drills. After importing the images, the test mounts the real link handlers and stand-in apps in two `--network=none` containers, builds the channel over Docker's standard streams, and checks two-way arguments for `xdg-open` and `gio open`, reverse rejection and disconnect cleanup. It does not run the real apps and does not replace the `ready` check or user authorization. Afterwards, confirm the containers and test images were removed. If it is interrupted, leave things as they are and do not run global cleanup commands.

## Quitting and recovery

Closing the display page is not quitting the apps. First save work and quit both apps normally inside the workspace, then confirm the foreground commands have ended. App sessions hold a shared lock; management operations need an exclusive lock, and leftover native containers also block shutdown and backup. Do not force-release locks or delete user data.

### Browser interaction acceptance (temporary guests only)

Developers can run an optional live check from a trusted source folder using local Chrome, Node.js and an installed Playwright. It opens a GTK test input box in a temporary desktop, simulates typing and file manager use, and writes about 1 MiB of synthetic data each to the projects and downloads folders. Use it only on a fresh, dedicated test guest with no personal data; do not operate other browsers at the same time or run it in a real signed-in environment. Creating the guest the first time may use the network; the steps below do not test internet egress.

In the first terminal, run the following with the absolute path of the complete ARM64 offline bundle. Note the temporary folder it prints. Do not substitute a real proxy or account.

```sh
trial=$(mktemp -d /private/tmp/harbor-desktop.XXXXXXXX)
echo "$trial"
printf '%s\n' '{"EGRESS_SERVER_IP":"192.0.2.10","SS_PASSWORD":"MDEyMzQ1Njc4OWFiY2RlZg=="}' |
  mac/Harbor.command create --offline /absolute/path/to/arm64-bundle --state-dir "$trial/state" --stdin
mac/Harbor.command open --no-browser --setup-dialog --state-dir "$trial/state"
```

After creation succeeds and the loopback address is ready, run this in a second terminal from the same source folder (replace the temporary folder name):

```sh
python3 -B tools/check_mac_desktop.py --disposable-state /private/tmp/harbor-desktop.XXXXXXXX/state
```

The script compares the guest and local certificates and uses a separate headless browser with an in-memory clipboard. It checks input, two-way toolbar text, web upload and download, a synthetic task during disconnect, reconnecting and two video sizes. On failure, confirm process state first and do not retry in an everyday environment. It does not accept the real system input method, system clipboard, accounts or real agent tasks.

When finished, press Ctrl+C in the first terminal to disconnect, then run `mac/Harbor.command stop --state-dir "$trial/state"`. Check the dedicated instance name and stopped state in `mac/Harbor.command status --state-dir "$trial/state"`. Stopping does not delete data. Only after confirming everything, remove this temporary guest and its disks, and finally the temporary folder. Do not delete other instances.

### Exporting to the Mac

Disconnect the launcher first and keep the dedicated guest running. In the main window choose "Stop desktop and export private backup", read the note in the folder picker, then pick a private local folder and confirm. Cancelling the picker does not shut anything down. After export the desktop services are stopped and the guest keeps running; you can reopen the desktop or choose "Stop workspace" to free resources. On failure, refresh the status first; do not delete the guest or repeat the operation.

**Backups are not encrypted**, and include the current proxy key, desktop files, native app data and the keyring. Use only a trusted, private local disk, and avoid cloud drives, shared folders and code repositories. The guest and the Mac each need room for a full copy. Keep the matching source bundle, offline bundle and the separate keyring password elsewhere. The backup does not include the previous proxy configuration, images or the guest identity on the Mac.

Command-line equivalent (run from trusted source of exactly the same version as the guest):

```sh
mkdir -m 700 "$HOME/Harbor-Private"
mac/Harbor.command backup --destination "$HOME/Harbor-Private" --confirm
```

On success it creates `harbor-private-<SHA256>.tar` and never overwrites a file of the same name. Keep the source bundle used for the export as well. In the main window you can choose "Verify private backup offline" and pick the original file you keep yourself; this works even before a guest exists. The Mac does not unpack it, and copied diagnostics contain only the verification state, not the backup path or contents. To check the file without starting a desktop, you can [rehearse a restore on Linux](BACKUP.md#mac-导出包恢复演练) (Chinese).

### Creating a workspace from a backup

Only for Apple Silicon Macs that **do not yet have a managed workspace**. You need the same source version as the export, a complete ARM64 offline bundle, a matching guest UID/GID and an archive under its original name that you trust. Stop any old workspace first and keep the originals. Do not delete the state folder or guest just to make this option appear. The digest detects corruption; it does not prove the source is trustworthy.

1. Double-click `mac/Harbor.command` and choose "Create workspace from backup". Pick the private archive first, then a separate ARM64 offline bundle folder. If you already verified an offline bundle in this window, that folder is reused. Do not put the private archive inside the offline bundle.
2. After the file, source version, project mount layout and offline bundle are verified, confirm "Restore and start desktop" separately. Cancelling before that creates no guest. The Mac needs at least 16 GiB plus twice the archive size; the guest disk has its own limits. Colima may need the network to initialize the system.
3. After verifying the guest identity, the launcher sends in the archive, which is re-checked and restored inside the guest using the backup's independent egress configuration, then installs offline and starts the desktop. It does not open the browser, start native apps or verify sign-in automatically. When the desktop is ready, check independent egress separately and review projects, downloads and app data.

After an interruption, confirm the original operation has ended, then refresh. With `installation=restore_pending`, choose "Continue restoring backup" and pick the same archive and offline bundle again. It only continues the original guest's task; it never asks for the proxy again or switches to a blank install. If identity, version, backup or folder layout cannot be verified, leave things as they are and do not empty folders. Passing offline verification does not guarantee compatible mounts, enough guest space or that accounts still work.

### Working only inside the Linux guest

The commands below keep the copy inside the guest and cannot protect against deleting the guest.

```sh
./harbor status --experimental-arm64 --json
./harbor stop --experimental-arm64 --json
./harbor backup /absolute/private/new-snapshot --experimental-arm64 --json
./harbor restore /absolute/private/new-snapshot /absolute/private/new-project --json
./harbor start --experimental-arm64 --json
```

Restore only creates a new project; the last command above starts the base of the original folder. Do not run two workspaces at once. Apps must be reopened explicitly. Backups do not include the offline bundle; keep the same version of the tools and artifacts, and follow the [backup safety requirements](BACKUP.md) (Chinese).
