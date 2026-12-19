"""On-demand Windows preparation window; no persistent service."""
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading

import desktop_viewer
import windows_workspace as workspace

LABELS = {
    'linux_x64': 'Linux x86_64', 'wsl2_kernel': 'WSL 2 kernel marker', 'ubuntu_24_04': 'Ubuntu 24.04',
    'regular_user': 'non-root user and group', 'python_310': 'Python 3.10+', 'root_ext4': 'ext4 root',
    'no_shared_mounts_seen': 'no shared mounts seen', 'no_windows_interop_seen': 'no Windows interop seen',
    'systemd': 'systemd init', 'disk_10_gib': 'at least 10 GiB free', 'docker_cli': 'Docker client binary',
    'docker_socket': 'local Docker socket', 'curl': 'curl binary',
}
ENGINE_LABELS = {
    'engine_linux_x64': 'Linux x64 engine', 'guest_kernel_match': 'engine matches guest kernel',
    'local_data_root': 'default data root', 'no_containers': 'no other containers',
    'seccomp_default': 'built-in seccomp profile', 'compose_version': 'Compose version query',
}
ERRORS = {
    'session_busy': 'A workspace operation is already running. Return to the original window and wait for it to end. Do not start it again.',
    'recovery_unconfirmed': 'Could not confirm the recovery state. Check the original window, dedicated engine and folders first. Do not overwrite or retry automatically.',
    'port_unavailable': 'Guest loopback port 3001 is unavailable. Check existing sessions. Do not stop other services or open ports.',
    'profile_missing': 'No workspace found for this mode. Check the offline/connected choice and the dedicated user; on first use, choose New.',
    'profile_exists': 'A same-version workspace already exists and was not overwritten. If you trust its source, choose the matching Reopen action.',
    'profile_unsafe': 'Workspace folder or permissions are wrong. Check symlinks, mounts and ownership. Do not force a takeover.',
    'profile_unconfirmed': 'Could not verify the existing workspace. Check the original source, original egress settings and first-creation record. Do not delete or overwrite.',
    'session_unconfirmed': 'Workspace start, stop or retention not confirmed. Check the dedicated engine, ports and workspace folders. Do not overwrite or retry automatically.',
    'connected_unconfirmed': 'Connected workspace not confirmed. Check the guest, egress settings, Chrome and stop state. A failed first check may still have kept the folder; do not overwrite or retry automatically.',
    'desktop_unconfirmed': 'Desktop, loopback certificate or cleanup not confirmed. Close the preview page and check the dedicated engine, port 3001 and task state. Do not retry automatically or skip certificate warnings.',
    'egress_lab_unconfirmed': 'Egress drill or cleanup not confirmed. Check the dedicated engine, disk space and task state. Do not retry automatically or bulk-delete.',
    'architecture': 'The folder already has files for another architecture. Choose a separate folder for amd64.',
    'requires_windows_x64': 'Guest checks only work on Windows x64.', 'wsl_missing': 'System WSL tools not found. On the Workspaces tab, choose "No WSL? Install guide".',
    'dedicated_guest_missing': 'No unique AgentHarbor-Lab found. On the Workspaces tab, choose "Prepare dedicated environment", or see docs/WINDOWS.md. Do not rename an everyday distribution to take it over.',
    'distro_exists': 'AgentHarbor-Lab already exists and was left unchanged. Check it with "View lab environment status"; do not prepare it again.',
    'import_directory': 'Choose an empty folder outside the project, on a fixed local disk, without an AgentHarbor-Lab subfolder.',
    'import_space': 'The disk holding the folder has less than 16 GiB free. Nothing was downloaded or registered.',
    'image_unconfirmed': 'The Ubuntu image size or SHA-256 does not match the pinned value. It was discarded and not registered. Check whether the network or a proxy altered the download.',
    'import_unconfirmed': 'Registration not confirmed. Check with wsl --list --verbose in PowerShell; do not prepare again.',
    'provision_failed': 'AgentHarbor-Lab is registered but not configured (commonly because WSL could not download packages). Once the original task has ended, you can run wsl --unregister AgentHarbor-Lab in PowerShell (this deletes all data in that environment) and prepare again.',
    'probe_incomplete': 'Diagnostics are incomplete. Check WSL and the dedicated environment. Do not start again.',
    'engine_unconfirmed': 'Could not confirm the local engine. Check services, socket ownership and permissions in the dedicated environment. Do not use a shared engine or elevate privileges.',
    'trial_incomplete': 'Transfer not confirmed. Check the dedicated environment, disk space and temp folder first. Do not retry automatically.',
    'engine_not_empty': 'The dedicated engine already has containers or images, so the test image was not imported. Do not clean up an everyday environment.',
    'container_unconfirmed': 'Isolation test or cleanup not confirmed. Check containers and images in the dedicated engine. Do not retry automatically or bulk-delete.',
    'firewall_unconfirmed': 'Shared firewall, loopback connection or cleanup not confirmed. Check the dedicated engine, port 3001 and task state. Do not open ports or retry automatically.',
    'loopback_unconfirmed': 'Local connection not confirmed. Check the dedicated environment, loopback forwarding and port 3001 usage. Do not open the firewall or stop other services.',
    'resume_refused': 'The server refused to resume, so the partial file was discarded. Choose the same folder to download again; complete files are reused.',
    'directory': 'Choose a separate folder outside the project.', 'base': 'Base image or firewall artifacts are incomplete.',
    'chrome': 'The internal Chrome package is missing or damaged.', 'download_incomplete': 'Download did not finish. Check the network, permissions and space, make sure the original task has ended, then choose the same folder to resume.',
}


def summary(report):
    if 'error' in report:
        if report['error'] == 'session_unconfirmed' and report.get('stage') in workspace.SESSION_STAGES:
            stage = report['stage']
            advice = {
                'wake': 'Check the startup state of the dedicated environment, regular user and Docker service. It may already be awake; do not start again.',
                'cache': 'The cache is missing, in use or failed verification. Switch to "Transfer each time"; do not overwrite the cache.',
                'configuration': 'Check the key format, proxy and DNS ports, timezone and original configuration.',
                'images': 'Check the offline bundle and guest free space.',
                'isolation': 'Check desktop services and the firewall. Do not loosen the isolation policy.',
                'chrome': 'Check the Chrome offline layer, version, proxy policy and PRoot support.',
                'egress': 'Check the egress mode, proxy, DNS and expected egress IPv4.',
                'window': 'Chrome window or first-run prompt not confirmed. Do not sign in.',
                'https': 'Check local loopback port 3001 and the certificate. Do not skip warnings.',
                'stop': 'Stop or retention not confirmed. Do not clear the engine or folders.',
            }.get(stage, 'Check the environment and workspace state.')
            return f'Not confirmed: {workspace.SESSION_STAGES[stage]}. {advice} Once the original task has ended, use "Recovery check". Do not retry automatically.'
        return ERRORS.get(report['error'], 'The operation did not finish.')
    if 'recovery' in report:
        states = report['recovery']
        labels = {'missing': 'not found; create only on first use', 'templates_match': 'same-version record matches; reopen if trusted',
                  'identity_present': 'record found; reopening needs the original version and egress settings',
                  'profile_unsafe': 'folder or permissions wrong; do not take over', 'profile_unconfirmed': 'identity not confirmed; do not overwrite'}
        return 'Offline: ' + labels[states['offline']] + '. Connected: ' + labels[states['connected']] + '. Desktop not started.'
    if 'session' in report:
        receipt = report['session']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('workspace') in ('create', 'resume')
                and receipt.get('stopped') is True and receipt.get('retained') is True):
            if 'egress' in receipt or 'chrome' in receipt:
                if receipt.get('egress') is not True or receipt.get('chrome') not in ('window', 'awaiting_consent'):
                    return ERRORS['connected_unconfirmed']
                return 'Connected workspace stopped and kept. Egress and Chrome window checks passed at startup; sign-in not verified.'
            return 'Offline workspace stopped. Files and desktop settings are kept in the dedicated guest; reopen with the same-version source and offline bundle.'
        return ERRORS['session_unconfirmed']
    if 'desktop_trial' in report:
        receipt = report['desktop_trial']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('desktop') is True
                and receipt.get('cleaned') is True):
            if 'chrome' in receipt:
                if receipt['chrome'] == 'awaiting_consent':
                    return 'The internal Chrome showed its first-run prompt; terms were not accepted. The temporary desktop was cleaned up; not signed in.'
                if receipt['chrome'] == 'window':
                    return 'Internal Chrome version, proxy policy and window checked. The temporary desktop was cleaned up; network and sign-in not verified.'
                return ERRORS['desktop_unconfirmed']
            return 'Temporary desktop ended. Isolation check and local HTTPS page check passed; test resources cleaned up. Video, apps and accounts not verified.'
        return ERRORS['desktop_unconfirmed']
    if 'egress_lab' in report:
        receipt = report['egress_lab']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('cleaned') is True
                and receipt.get('phases') == workspace.wsl_guest_probe.PHASES):
            return 'Seven-stage drill passed; test resources cleaned up. Internal proxy and tunneled DNS worked, with no direct fallback during failures. Real public egress and desktop not verified.'
        return ERRORS['egress_lab_unconfirmed']
    if report.get('firewall') is True:
        if all(report.get(key) is True for key in ('ok', 'loopback', 'cleaned')):
            return 'Shared firewall test passed: rules, TCP DNS direct rejection and local loopback checked; test resources cleaned up. Proxy and desktop not verified yet.'
        return ERRORS['firewall_unconfirmed']
    if report.get('container') is True:
        if report.get('ok') is True and report.get('cleaned') is True:
            return 'Offline image imported, no-network container isolation check passed, and container and image lists confirmed empty. Desktop not deployed yet.'
        return ERRORS['container_unconfirmed']
    if report.get('provisioned') is True:
        if report.get('ok') is True and report.get('registered') is True:
            return 'Dedicated environment AgentHarbor-Lab created and configured (Ubuntu 24.04, local Docker, regular user harbor); currently stopped. Next: prepare the offline bundle, then create a workspace with "Allow wake this time" ticked.'
        return ERRORS['provision_failed']
    if report.get('ok') is True and report.get('loopback') is True:
        return 'This machine received test data from the dedicated environment; the temporary listener has ended. Desktop, browser and independent egress not verified yet.'
    if report.get('ok') is True and 'trial' in report:
        return 'The offline bundle was verified item by item in a guest temp folder and cleaned up. No images imported and no desktop installed.'
    if report.get('ok') is True:
        return 'amd64 base and internal Chrome verified. Workspace not installed yet.'
    if report.get('guest') == 'stopped':
        return 'The dedicated environment is stopped; guest checks were not run. Tick "Allow wake this time" when creating or reopening.'
    if 'checks' not in report:
        return 'The dedicated environment is running. To check system requirements, choose "Check lab environment".'
    labels = LABELS | ENGINE_LABELS if report.get('engine_checked') is True else LABELS
    failed = [key for key in labels if report['checks'].get(key) is not True]
    if failed:
        advice = 'Check system and dependency versions in the dedicated environment. Do not change an everyday environment.'
        if {'no_shared_mounts_seen', 'no_windows_interop_seen', 'root_ext4'} & set(failed):
            advice = 'Check whether the dedicated environment shares Windows files, interop or an external engine. Do not copy data in.'
        elif 'regular_user' in failed:
            advice = 'Make sure the dedicated distribution defaults to a regular user. Do not run as root.'
        elif 'no_containers' in failed:
            advice = 'Check the original task. Do not bulk-clean existing containers.'
        elif {'docker_cli', 'docker_socket', 'compose_version', 'systemd'} & set(failed):
            advice = 'Needs a dedicated local Docker and Compose managed by systemd. Do not expose the socket or borrow a shared engine.'
        return 'These requirements are not confirmed; stop deploying:\n' + ', '.join(labels[key] for key in failed) + '. ' + advice
    if report.get('engine_checked') is True:
        return 'Engine pre-check passed. Actual isolation and browser connection not verified yet; do not start deploying on this basis.'
    return 'Basic requirements passed. You can choose "Check dedicated engine" separately; Docker not connected yet.'


def proxy_dialog(root, mode):
    import tkinter as tk
    from tkinter import messagebox, ttk

    dialog = tk.Toplevel(root)
    dialog.title('Workspace egress')
    dialog.transient(root)
    panel = ttk.Frame(dialog, padding=16)
    panel.grid()
    modes = {'Direct (this computer\'s connection)': 'direct', 'Shadowsocks-2022 proxy': 'shadowsocks'}
    ttk.Label(panel, text='Egress').grid(row=0, column=0, sticky='w', pady=4)
    mode_box = ttk.Combobox(panel, width=30, state='readonly', values=list(modes))
    mode_box.current(0)
    mode_box.grid(row=0, column=1, padx=6)
    fields = [('EGRESS_SERVER_IP', 'Proxy IPv4 (Shadowsocks only)', ''), ('EGRESS_SERVER_PORT', 'Proxy port', '28443'),
              ('SS_PASSWORD', 'Proxy key (Shadowsocks only)', ''), ('DNS_UPSTREAM_IP', 'DNS resolver IPv4', '1.1.1.1'),
              ('DNS_UPSTREAM_PORT', 'DNS TCP port', '53'), ('SANDBOX_TZ', 'Display timezone', 'Etc/UTC'),
              ('EXPECTED_EGRESS_IP', 'Expected egress IPv4 (optional)', '')]
    entries = {}
    for index, (key, label, default) in enumerate(fields, start=1):
        ttk.Label(panel, text=label).grid(row=index, column=0, sticky='w', pady=4)
        entry = ttk.Entry(panel, width=32, show='*' if key == 'SS_PASSWORD' else '', exportselection=False)
        entry.insert(0, default)
        entry.grid(row=index, column=1, padx=6)
        entries[key] = entry
    text = ('Creates a separate folder and installs the internal Chrome. ' if mode == 'create' else 'Loads the existing desktop and its startup programs. Except for the key, enter the first-time configuration. ')
    ttk.Label(panel, wraplength=400, text=text + 'Trusted dedicated guest only. Starting uses the network: api.ipify.org is queried from the desktop. '
              'With Shadowsocks, a direct connection to 1.1.1.1:443 is tested to confirm it is blocked; in direct mode, private networks are tested to confirm they are unreachable. '
              'The Chrome process sandbox is not enabled; do not sign in. The key is entered each time; an abnormal interruption may leave configuration behind.').grid(
                  row=len(fields) + 1, columnspan=2, pady=12)
    settings = {}

    def submit():
        values = {key: entry.get() for key, entry in entries.items()}
        values['EGRESS_MODE'] = modes[mode_box.get()]
        if values['EGRESS_MODE'] == 'direct':
            values.update(EGRESS_SERVER_IP='', SS_PASSWORD='')
        try:
            workspace.wsl_guest_probe.validate_proxy(values)
        except ValueError:
            messagebox.showerror('Invalid configuration', 'Check the egress mode, IPv4 addresses, ports, key and timezone. The proxy port cannot be 53.', parent=dialog)
            return
        settings.update(values)
        entries['SS_PASSWORD'].delete(0, 'end')
        dialog.destroy()

    ttk.Button(panel, text='Cancel', command=dialog.destroy).grid(row=len(fields) + 2, column=0)
    ttk.Button(panel, text='Confirm network check and start', command=submit).grid(row=len(fields) + 2, column=1)
    dialog.bind('<Escape>', lambda event: dialog.destroy())
    dialog.grab_set()
    root.wait_window(dialog)
    return settings or None


def run(smoke=False):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    if smoke:
        root.withdraw()
    root.title('Agent Harbor · Windows (experimental)')
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.grid()
    ttk.Label(panel, text='Local workspace', font=('Segoe UI', 16, 'bold')).grid(row=0, sticky='w')
    ttk.Label(panel, text='For a dedicated lab environment only; do not sign in to accounts. Workspaces keep data; temporary desktops do not.').grid(row=1, pady=10)
    result = tk.StringVar(value='First time? Set up WSL 2, then choose "Prepare dedicated environment" and "Download or complete offline bundle".')
    messages = queue.Queue()
    buttons = []
    progress = ttk.Progressbar(panel, mode='indeterminate')
    stop = threading.Event()
    ready = object()
    progress_event = object()

    def wait_for_stop(process, certificate, connected):
        messages.put((ready, connected, process, certificate))
        while not stop.wait(0.5):
            if process.poll() is not None:
                raise ValueError('Guest exited')

    def stop_session():
        if messagebox.askokcancel('Stop workspace', 'Save your files first. Stop the desktop and all tasks and keep the workspace?', default='cancel'):
            stop_button.state(['disabled'])
            viewer_button.state(['disabled'])
            result.set('Stopping and checking what was kept. Please wait.')
            progress.start()
            stop.set()

    def show_viewer(process, certificate):
        if not desktop_viewer.launch(3001, certificate, process):
            messagebox.showerror('Cannot open desktop', 'Check the connection and the system Edge or Chrome. Do not skip certificate warnings.')

    def worker(arguments, settings, cache, wake):
        try:
            if arguments[0] in ('create', 'resume'):
                connected = settings is not None
                folder = None if cache == 'reuse' else Path(arguments[2])
                report = workspace.workspace_session(folder, arguments[0],
                                                     lambda process, certificate: wait_for_stop(process, certificate, connected),
                                                     settings=settings, cache=cache, wake=wake,
                                                     progress=lambda stage: messages.put((progress_event, stage)))
                text = summary(report)
                if report.get('ok') and cache:
                    text += ' Public base cache verified and kept.' if cache == 'save' else ' Images were not resent this time.'
                messages.put(text)
                return
            if arguments[0] == 'download' and '--confirm' not in arguments:
                plan = workspace.bundle_check.download_plan(Path(arguments[-1]), 'amd64', 'chrome')
                messages.put((arguments, plan))
                return
            interpreter = Path(sys.executable).with_name('python.exe')
            completed = subprocess.run([str(interpreter), '-B', str(Path(workspace.__file__)), *arguments],
                                       stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            text = summary(json.loads(completed.stdout))
        except workspace.SessionFailure as error:
            text = summary({'error': 'session_unconfirmed', 'stage': error.stage})
        except workspace.bundle_check.InvalidBundle as error:
            text = summary({'error': error.component})
        except (ValueError, TypeError, KeyError, OSError, queue.Empty, workspace.http.client.HTTPException, subprocess.SubprocessError):
            text = ERRORS['session_unconfirmed'] if arguments[0] in ('create', 'resume') else 'No valid result received. Check the task state.'
            if settings is not None:
                text = ERRORS['connected_unconfirmed']
        finally:
            if settings is not None:
                settings.clear()
        messages.put(text)

    def poll():
        try:
            text = messages.get_nowait()
        except queue.Empty:
            root.after(200, poll)
            return
        if isinstance(text, tuple) and text[0] is progress_event:
            result.set(workspace.SESSION_STAGES[text[1]] + '…')
            root.after(10, poll)
            return
        progress.stop()
        if isinstance(text, tuple) and text[0] is ready:
            tabs.select(workspaces)
            status = 'Egress check passed; the internal Chrome showed its window or first-run prompt. ' if text[1] else 'Offline workspace started. '
            result.set(status + 'Choose "Open desktop" to use a separate Edge or Chrome window. Stop if you see a certificate warning. Closing the window does not stop the workspace.')
            viewer_button.configure(command=lambda: show_viewer(text[2], text[3]))
            viewer_button.state(['!disabled'])
            stop_button.state(['!disabled'])
            root.protocol('WM_DELETE_WINDOW', stop_session)
            root.after(200, poll)
            return
        stop_button.state(['disabled'])
        viewer_button.state(['disabled'])
        if isinstance(text, tuple):
            arguments, plan = text
            text = workspace.bundle_check.download_summary(plan)
            if plan['space_ok'] and messagebox.askokcancel('Prepare the amd64 offline bundle?',
                    text + '\nAfter you confirm, missing public images and Chrome are fetched over this machine\'s network.', default='cancel'):
                launch([*arguments, '--confirm'])
                return
            if plan['space_ok']:
                text = 'Cancelled. Nothing was downloaded.'
        result.set(text)
        cache_choice.state(['!disabled'])
        wake_choice.state(['!disabled'])
        for button in buttons:
            button.state(['!disabled'])
        root.protocol('WM_DELETE_WINDOW', root.destroy)

    def start(action, connected=False):
        if action == 'wsl-guide':
            command = 'wsl --install --no-distribution'
            if messagebox.askokcancel('Install WSL 2 for the first time',
                    'In a PowerShell opened with "Run as administrator", run the command below. It installs only Microsoft\'s WSL components:\n\n'
                    + command + '\n\nOK copies the command. If Windows asks to restart, save your work first. '
                    'Then run wsl --status in a normal PowerShell, reopen Harbor and choose "Prepare dedicated environment". '
                    'Skip this step if WSL 2 is already enabled.', parent=root):
                root.clipboard_clear()
                root.clipboard_append(command)
                result.set('WSL install command copied. Run it in an administrator PowerShell; if a restart is needed, reopen Harbor afterwards.')
            return
        arguments = ['desktop', '--' + action] if action in ('preview', 'chrome') else [action]
        cache = None
        if action in ('create', 'resume'):
            cache = (None, 'save', 'reuse')[cache_choice.current()]
            if cache == 'reuse' and action == 'create':
                messagebox.showinfo('New workspace', 'Creating needs the offline bundle. Choose "Transfer each time" or "Transfer and cache" instead.')
                return
        if action == 'prepare-guest':
            folder = filedialog.askdirectory(title='Choose a local folder for the dedicated environment (outside the project, at least 16 GiB free)', mustexist=True)
            if not folder:
                return
            arguments.extend(['--folder', folder])
        elif cache != 'reuse' and arguments[0] in ('download', 'verify', 'trial', 'container', 'firewall', 'egress-lab', 'desktop', 'create', 'resume'):
            folder = filedialog.askdirectory(title='Choose an amd64 offline folder outside the project', mustexist=True)
            if not folder:
                return
            arguments.extend(['--folder', folder])
        if connected:
            settings = proxy_dialog(root, action)
            if settings is not None:
                launch(arguments, settings, cache)
            return
        prompts = {
            'prepare-guest': 'Create the dedicated WSL 2 environment AgentHarbor-Lab? The official Canonical Ubuntu 24.04 WSL image (about 340 MB, checked against a pinned SHA-256) is downloaded over this machine\'s network and registered in the chosen folder. Docker, Compose, Python and curl are then installed from a pinned snapshot, a regular user harbor is created, and Windows drive mounts and interop are turned off. Other distributions and Docker Desktop are not changed. Takes about 5–15 minutes. If you had no distribution before, it may become the default.',
            'create': 'Create an offline workspace in AgentHarbor-Lab and start the desktop? Uses only a blank dedicated engine and copies in the base and public templates. Files and settings are kept after stopping; sign-in is not supported. May wake WSL; an abnormal interruption may leave resources behind.',
            'resume': 'Reopen the same-version offline workspace from AgentHarbor-Lab? Saved desktop configuration and files are loaded, and startup programs in them may run. Open only a workspace you trust; do not sign in. May wake WSL.',
            'chrome': 'Blank AgentHarbor-Lab only. Transfer the full offline bundle, install and start the internal Chrome on a temporary desktop, then clean up? The local browser is not opened, terms are not accepted and nothing is signed in. The Chrome process sandbox is not enabled. May wake WSL; an interruption may leave resources behind.',
            'desktop': 'Blank AgentHarbor-Lab only. Start a temporary desktop, proxy and firewall offline, check the HTTPS page at 127.0.0.1:3001, then clean up? No browser is opened. May wake WSL; an interruption may leave resources behind.',
            'preview': 'Blank AgentHarbor-Lab only. Start a temporary desktop, proxy and firewall offline and open a 2-minute browser preview? Local 127.0.0.1:3001 only, cleaned up afterwards. May wake WSL; an interruption may leave resources behind. Do not sign in, upload data, paste sensitive information or ignore certificate warnings.',
            'egress-lab': 'Blank AgentHarbor-Lab only. Copy in the offline base and public templates, create a temporary internal network and containers, and simulate proxy and DNS failure and recovery? No real keys, no published ports, no public probes. Cleaned up afterwards; an interruption may leave resources behind. May wake WSL.',
            'firewall': 'Blank AgentHarbor-Lab only. Build a temporary firewall offline, let it manage its own container network, publish temporarily on guest 127.0.0.1:3001 and receive random data from Windows? The host firewall is not changed and no real proxy is used. Cleaned up afterwards; an interruption may leave resources behind. May wake WSL during the check.',
            'container': 'Blank dedicated engine only. Import an Alpine image offline in AgentHarbor-Lab and run a read-only, no-network, non-root test container? The test container and image are cleaned up afterwards; no desktop is installed. An interruption may leave artifacts behind; may wake WSL during the check.',
            'probe': 'Run read-only checks in AgentHarbor-Lab? The running state is confirmed first; if it is shut down at that moment, calling WSL may still wake it.',
            'engine': 'Recheck basic requirements in AgentHarbor-Lab and query the local Docker engine and Compose versions read-only? No containers are created. If it shuts down during the check, calling WSL may still wake it.',
            'recovery': 'Check the dedicated engine and both workspaces\' folders and identity records in AgentHarbor-Lab? Account and project contents are not read, no desktop is started and no files are changed. May wake WSL.',
            'trial': 'Recheck AgentHarbor-Lab and the local engine, transfer the verified public offline bundle to a guest temp folder (about 1.76 GB), verify and clean up? Nothing is installed. If it shuts down during the check, calling WSL may still wake it.',
            'loopback': 'Recheck AgentHarbor-Lab and the local engine, listen temporarily on guest 127.0.0.1:3001 and receive one random test payload from Windows? Network settings are not changed. If it shuts down during the check, calling WSL may still wake it.',
        }
        if action in prompts:
            if not messagebox.askokcancel('Confirm', prompts[action], default='cancel'):
                return
            arguments.append('--confirm')
        launch(arguments, cache=cache)

    def launch(arguments, settings=None, cache=None):
        wake = arguments[0] in ('create', 'resume') and wake_allowed.get()
        wake_allowed.set(False)
        if wake and not messagebox.askokcancel('Allow wake this time?',
                'Starts AgentHarbor-Lab only if it exists and is stopped. Its startup services may run. Make sure it is a trusted dedicated environment. Stopping the desktop does not force WSL to shut down.', default='cancel'):
            if settings is not None:
                settings.clear()
            return
        stop.clear()
        cache_choice.state(['disabled'])
        wake_choice.state(['disabled'])
        for button in buttons:
            button.state(['disabled'])
        root.protocol('WM_DELETE_WINDOW', lambda: messagebox.showinfo('Agent Harbor', 'A task is still running. Please wait for it to finish.'))
        result.set('Checking local files and space…' if arguments[0] == 'download' and '--confirm' not in arguments else 'Working. Do not start it again.')
        if arguments[0] == 'desktop':
            result.set('Transferring the offline bundle, starting a temporary desktop and checking HTTPS. Please wait for cleanup to finish. ' +
                       ('The preview lasts about 2 minutes and keeps no files.' if '--preview' in arguments else ''))
        progress.start()
        threading.Thread(target=worker, args=(arguments, settings, cache, wake)).start()
        root.after(200, poll)

    tabs = ttk.Notebook(panel)
    tabs.grid(row=2, sticky='ew')
    workspaces = ttk.Frame(tabs, padding=10)
    advanced = ttk.Frame(tabs, padding=10)
    for page, title in ((workspaces, 'Workspaces'), (advanced, 'Diagnostics and temporary preview')):
        tabs.add(page, text=title)
        for column in (0, 1):
            page.columnconfigure(column, weight=1, uniform='actions')

    def actions(page, row, items, connected=False):
        for index, (label, action) in enumerate(items):
            button = ttk.Button(page, text=label, command=lambda name=action: start(name, connected))
            button.grid(row=row + index // 2, column=index % 2, sticky='ew', padx=4, pady=4, ipady=4)
            buttons.append(button)

    ttk.Label(workspaces, text='1  First time: prepare the dedicated environment and offline bundle').grid(row=0, columnspan=2, sticky='w', pady=5)
    actions(workspaces, 1, [('No WSL? Install guide', 'wsl-guide'), ('Prepare dedicated environment', 'prepare-guest'), ('Download or complete offline bundle', 'download'),
                            ('Verify existing offline bundle', 'verify')])
    ttk.Label(workspaces, text='2  Choose a workspace and base source').grid(row=3, column=0, sticky='w', pady=5)
    cache_choice = ttk.Combobox(workspaces, state='readonly', values=('Transfer each time', 'Transfer and cache (about 1.1 GB in guest)', 'Reopen from cache'))
    cache_choice.current(0)
    cache_choice.grid(row=3, column=1, sticky='ew', padx=4, pady=4)
    wake_allowed = tk.BooleanVar(value=False)
    wake_choice = ttk.Checkbutton(workspaces, text='Allow wake this time for a stopped AgentHarbor-Lab', variable=wake_allowed)
    wake_choice.grid(row=4, columnspan=2, sticky='w', padx=4, pady=4)
    actions(workspaces, 5, [('New offline workspace', 'create'), ('Reopen offline workspace', 'resume')])
    actions(workspaces, 6, [('New connected workspace', 'create'), ('Reopen connected workspace', 'resume')], connected=True)
    ttk.Label(workspaces, text='3  Open the desktop when ready; stop after saving files').grid(row=7, columnspan=2, sticky='w', pady=5)
    viewer_button = ttk.Button(workspaces, text='Open desktop', state='disabled')
    viewer_button.grid(row=8, column=0, sticky='ew', padx=4, pady=4, ipady=4)
    stop_button = ttk.Button(workspaces, text='Stop and keep', command=stop_session, state='disabled')
    stop_button.grid(row=8, column=1, sticky='ew', padx=4, pady=4, ipady=4)
    actions(advanced, 0, [('View lab environment status', 'status'), ('Check lab environment', 'probe'),
                          ('Check dedicated engine', 'engine'), ('Recovery check', 'recovery'), ('Rehearse offline transfer', 'trial'),
                          ('Test local connection', 'loopback'), ('Test offline container isolation', 'container'),
                          ('Test shared firewall', 'firewall'), ('Rehearse proxy and DNS failure', 'egress-lab'),
                          ('Check temporary desktop', 'desktop'), ('2-minute browser preview', 'preview'), ('Test internal Chrome', 'chrome')])
    progress.grid(row=3, sticky='ew', pady=12)
    ttk.Label(panel, textvariable=result, wraplength=410, justify='left').grid(row=4, sticky='w')
    if smoke:
        root.update_idletasks()
        if wake_allowed.get() or tabs.select() != str(workspaces) or not all(button.instate(['disabled']) for button in (viewer_button, stop_button)):
            raise ValueError('Unexpected dashboard startup state')
        tabs.select(advanced)
        root.update_idletasks()
        root.destroy()
        return len(buttons) + 2
    root.mainloop()


if __name__ == '__main__':
    run()
