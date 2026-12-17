ObjC.import('AppKit');

function failureHint(reason) {
    const hints = {
        preflight: 'Launch preparation failed. Refresh local status and check isolation.',
        package: 'Unpacking or verification failed. Check the offline bundle and disk space.',
        keyring_input: 'Keyring input or data check failed. Keep the existing data.',
        keyring_start: 'Check keyring unlock and app start. Do not reset the data.',
        container: 'Check the app container and executable.',
        process: 'The app session ended unexpectedly. The cause is not confirmed yet.',
        cancelled: 'Cancelled, or input could not be made safely. Start the launch again.',
        launcher: 'The launcher could not create the process. Check guest resources.',
        unknown: 'Launch did not finish. Refresh local status.'
    };
    return Object.hasOwnProperty.call(hints, reason) ? hints[reason] : hints.unknown;
}

function guidance(report) {
    if (report.tools_result === 'manual') return '/opt/homebrew/bin/brew was not found. Prepare a trusted Homebrew yourself, or install the missing tools manually as the Mac guide describes, then refresh.';
    if (report.tools_result === 'changed') return 'Tool versions or local state changed, so nothing was installed. Refresh and check again.';
    if (report.tools_result === 'incompatible') return 'Homebrew offers a Colima other than the validated 0.10.3, so nothing was installed. Prepare a compatible version as the Mac guide describes, without overwriting your everyday setup.';
    if (report.tools_result === 'unconfirmed') return 'Tool preparation was not confirmed. Check Homebrew, installed versions and the network, and refresh once the original task has ended. Do not overwrite older versions.';
    if (report.tools_result === 'ready') return 'Tools check passed. No guest has been created yet. Choose an existing offline bundle or download one, then create the workspace.';
    if (report.restore_result === 'ready') return 'Restored from backup and passed the local desktop check. Check the independent egress and your data before opening apps. Account sign-in is not verified.';
    if (report.restore_result === 'space') return 'Not enough disk space. A new restore guest needs at least 16 GiB plus twice the archive size.';
    if (report.restore_result === 'layout') return 'The backup\'s project or download folders do not match the ARM64 layout, so a restore could hide files. Keep the original and rehearse the restore in a separate Linux folder.';
    if (report.restore_result === 'unconfirmed') return 'Restore not confirmed. Keep the original, refresh, and check the guest, same-version source, original backup, user UID/GID and disk space. Do not create it again.';
    if (report.restore_result) return guidance({backup_check: report.restore_result});
    if (report.backup_check) {
        const results = {
            verified: 'Archive, snapshot contents and current version match. Not unpacked or restored; this does not mean accounts work.',
            file: 'Choose the private backup file under its original name, readable and writable only by you. Do not choose a link or a file inside the source folder.',
            damaged: 'The file does not match the digest in its original name. Keep the original and check the transfer was complete. Do not rename it to bypass the check.',
            source: 'The current source failed verification. Use trusted, unmodified source.',
            changed: 'The file changed during the check. Make sure copying or export has finished.',
            version_mismatch: 'The snapshot does not match the current source version. Use the same-version source kept from export.',
            unconfirmed: 'Backup integrity could not be confirmed. Keep the original; do not unpack it or overwrite the workspace.'
        };
        return Object.hasOwnProperty.call(results, report.backup_check) ? results[report.backup_check] : results.unconfirmed;
    }
    if (report.open_failure) {
        const hints = {
            cancelled: 'Cancelled. No guest was created.',
            configuration: 'Configuration failed the check. No guest was created. Recheck proxy, DNS and timezone on this Mac.',
            identity: 'Could not verify the guest identity or configuration. Keep the original state folder; do not take over or rebuild it.',
            certificate: 'The local entry certificate does not match the guest. Do not sign in or ignore the warning. First check port usage and guest identity.',
            firewall: 'The firewall is not ready or egress rules do not match, so startup stopped. Do not sign in or rebuild the firewall on its own.',
            policy: 'Workspace version or isolation configuration does not match. Keep the original environment and check the same-version launcher and backup.',
            services: 'Base services did not finish starting. Refresh and check the whole service group; do not start containers individually.',
            desktop: 'The desktop failed the local check, so the entry was not opened. Refresh and check service status.',
            connection: 'Could not connect to the desktop panel. Check for an existing launcher and local port usage.',
            busy: 'Another operation is in progress. Refresh after it ends.',
            timeout: 'Timed out waiting; the task may still be running. Refresh and check status first. Do not create or start again.',
            unconfirmed: 'The result could not be confirmed. Refresh and check status first. Do not create again or delete data.'
        };
        return Object.hasOwnProperty.call(hints, report.open_failure) ? hints[report.open_failure] : hints.unconfirmed;
    }
    if (report.backup === 'verified') return 'Private backup verified and exported. Desktop services are stopped; the guest is still running. You can reopen the desktop or stop the workspace.';
    if (report.backup === 'unconfirmed') return 'Export not confirmed. Check the version, folder permissions and free space on both sides. Services may be stopped; refresh status first.';
    if (report.installation === 'version_mismatch') return 'The first install used a different version. Switch back to the original launcher; do not overwrite data.';
    if (report.resume_failed) return 'Could not confirm the install finished. Check guest identity, version, offline bundle and free space. Do not retry blindly.';
    if (report.installation === 'installing') return 'First install in progress. Please wait.';
    if (report.installation === 'restore_pending' && !report.bundle) return 'Restore not finished. Once the original task has ended, choose "Continue restoring backup" and select the original backup and ARM64 offline bundle again.';
    if (report.installation === 'interrupted') return 'First install not finished. Once the original operation has ended, choose "Continue first install". Identity and import progress are checked first.';
    const bundle = {verified: 'Offline bundle verified. Creating a workspace or restoring from backup will use this folder.',
        directory: 'Choose a separate folder outside the project that is accessible and is not a link.',
        architecture: 'The folder already has files for another architecture. Choose a separate folder for ARM64.',
        download_failed: 'Download did not finish. Check the network, space and folder contents, make sure no other download is running, then choose the same folder to resume.',
        resume_refused: 'The server refused to resume, so the partial file was discarded. Choose the same folder to download again; complete files are reused.',
        base: 'Base image or firewall files are missing, damaged or the wrong architecture. Use a separate ARM64 folder.',
        chrome: 'The Chrome package is missing or damaged. Choose "Download or complete offline bundle".',
        claude: 'The Claude package is missing or damaged. Complete the full desktop bundle.',
        keyring: 'Keyring dependencies are missing or damaged. Complete the full desktop bundle.'};
    if (report.bundle && report.bundle !== 'verified') return bundle[report.bundle];
    if (report.blockers && report.blockers.length) {
        const missing = {colima_missing: 'Colima 0.10.3', docker_missing: 'Docker CLI', ssh_missing: 'system SSH',
            colima_incompatible: 'Colima version mismatch (only 0.10.3 is validated)', colima_unconfirmed: 'Colima version unreadable',
            python3_missing: 'Python 3.10+', osascript_missing: 'osascript', regular_user_required: 'a regular (non-root) user',
            creation_disk_below_16_gib: 'at least 16 GiB free disk'};
        return 'Check local requirements: ' + report.blockers.map(key => missing[key]).join(', ') + '. Refresh local status when done.';
    }
    if (report.bundle === 'verified') return bundle.verified;
    if (report.egress_change === 'pending') return 'Egress change did not finish. Make sure the original operation has ended, then restore the previous egress. Do not install again.';
    if (report.egress_result === 'unconfirmed') return 'Completion not confirmed. Check status and guest version. Do not retry blindly.';
    if (report.egress_result === 'restored') return 'Previous configuration restored. Check the independent egress again before signing in.';
    if (report.egress_result === 'replaced') return 'Configuration replaced. Check the independent egress; if it fails you can restore the previous egress.';
    if (report.disconnect_refused) return 'Apps are still running. Save your work and quit the apps normally before disconnecting.';
    if (report.reopen_failed) return 'Could not confirm the desktop connection or open the browser. Do not sign in; check the connection and refresh.';
    if (report.busy && report.vm !== 'running') return 'The launcher is busy. Refresh in a moment.';
    if (report.vm === 'absent') return 'No offline bundle? Choose "Download or complete offline bundle". With an ARM64 offline bundle already, verify it first or create directly.';
    if (report.vm === 'stopped') return 'The workspace is shut down. Opening the desktop starts the dedicated guest.';
    if (report.services === 'unverified') return 'Could not verify the workspace. Check install progress, requirements and status. Do not delete data.';
    if (report.services === 'stopped') return 'Desktop services are stopped. Reopen the desktop, or choose "Stop workspace" to shut down the guest.';
    if (report.services === 'incomplete') return 'Not all services are running. Check startup progress or reopen the desktop.';
    if (report.desktop !== 'ready') return 'The desktop failed the local check. Do not sign in; refresh later or see the troubleshooting guide.';
    if (report.egress === 'failed') {
        if (report.egress_detail === 'local') return 'Local isolation check failed, so the public test was skipped. Do not sign in; refresh and check desktop status first.';
        if (report.egress_detail === 'direct') return 'Could not confirm the firewall blocks direct connections. Do not sign in; check guest version and firewall. Do not switch to direct.';
        if (report.egress_detail === 'proxy') return 'The proxy did not return a valid public IPv4. Do not sign in; check proxy configuration, tunneled DNS and the check service.';
        if (report.egress_detail === 'mismatch') return 'Actual egress does not match the expected IPv4. Do not sign in; confirm the egress address with your proxy provider first.';
        return 'Egress failed or the check was interrupted. Do not sign in; check proxy, DNS and isolation status.';
    }
    if (report.egress === 'unchecked') return 'Check egress before signing in. Apps being ready does not mean they are online or signed in.';
    if (report.chrome === 'awaiting_consent') return 'Review Chrome\'s first-run terms yourself in the workspace Chrome.';
    if (report.chrome === 'unverified' || report.claude === 'unverified') return 'App check failed. Look at the desktop window and refresh.';
    return 'Open apps in the browser desktop and confirm sign-in yourself. Check egress again after network changes.';
}

function dashboard(report, options) {
    const alert = $.NSAlert.alloc.init;
    const connected = options.includes('disconnect');
    alert.messageText = connected ? 'Agent Harbor · Desktop connected' : 'Agent Harbor · Local workspace';
    const labels = {absent: 'not started', stopped: 'stopped', running: 'running', ready: 'ready',
        unchecked: 'not checked', unverified: 'not verified', incomplete: 'partly running', failed: 'failed',
        passed: 'passed this time', awaiting_consent: 'terms not reviewed'};
    const names = {open: report.vm === 'absent' ? 'Create workspace' : 'Open browser desktop',
        'restore-backup': report.installation === 'restore_pending' ? 'Continue restoring backup' : 'Create workspace from backup',
        'open-links': 'Open desktop with link experiment this time',
        resume: 'Continue first install', backup: 'Stop desktop and export private backup', 'check-backup': 'Verify private backup offline',
        'prepare-tools': 'Prepare missing tools with Homebrew',
        'verify-bundle': 'Verify existing offline bundle', 'download-bundle': 'Download or complete offline bundle',
        reopen: 'Reopen browser desktop', viewer: 'Open desktop in a separate Chrome window', refresh: 'Refresh local status', copy: 'Copy redacted diagnostics',
        'change-egress': 'Change independent egress', 'restore-egress': 'Restore previous egress',
        resources: 'View resource usage', 'check-egress': 'Check independent egress', stop: 'Stop workspace'};
    const rows = report.vm === 'absent' ? ['First use · Apple Silicon', 'Prepare offline bundle → enter independent proxy → open desktop'] :
        ['Dedicated guest: ' + labels[report.vm],
        'Base services: ' + labels[report.services], 'Local desktop: ' + labels[report.desktop],
        'Independent egress: ' + labels[report.egress], 'Chrome: ' + labels[report.chrome],
        'Claude: ' + labels[report.claude], 'Account sign-in: confirmed only by you'];
    if (report.egress === 'passed') {
        rows.push(report.egress_detail === 'matched' ? 'Expected egress IPv4: matched' : 'No expected egress IPv4 set; address not checked');
    }
    for (const name of ['chrome', 'claude']) {
        if (report.last_failures && report.last_failures[name]) {
            rows.push((name === 'chrome' ? 'Chrome' : 'Claude') + ' last launch: ' + failureHint(report.last_failures[name]));
        }
    }
    const usage = report.resources;
    if (usage === 'failed') {
        rows.push('Did not get a complete sample. Refresh status and sample again once apps settle.');
    } else if (usage) {
        rows.push('', 'This sample · median of 3 (CPU 100% = one core)');
        const titles = {workspace: 'Containers total', chrome: 'of which Chrome', claude: 'of which Claude'};
        for (const name of ['workspace', 'chrome', 'claude']) {
            if (usage[name]) rows.push(titles[name] + ': ' + usage[name].mib + ' MiB · CPU ' + usage[name].cpu + '%');
        }
        rows.push('Container memory peak: ' + usage.workspace.peak_mib + ' MiB',
            'Linux guest used: ' + usage.host.mib + ' MiB (including containers)');
    }
    if (report.bundle === 'verified') rows.push('ARM64 full desktop bundle: verified');
    if (connected) rows.push('Keep this window open. You can choose to stop after disconnecting.');
    else if (report.busy) rows.push('The launcher is busy. Quit apps and the launcher before stopping.');
    alert.informativeText = rows.join('\n') + '\n\n' + guidance(report);
    const menu = $.NSPopUpButton.alloc.initWithFramePullsDown($.NSMakeRect(0, 0, 340, 30), false);
    options.filter(action => action !== 'disconnect').forEach(action => menu.addItemWithTitle(names[action]));
    alert.accessoryView = menu;
    alert.addButtonWithTitle('Run');
    alert.addButtonWithTitle(connected ? 'Disconnect' : 'Close');
    return {alert, menu};
}

function progress(action) {
    const alert = $.NSAlert.alloc.init;
    const labels = {create: 'Preparing the guest and importing the offline bundle', open: 'Starting and verifying the desktop',
        'query-tools': 'Querying versions offered by Homebrew', 'install-tools': 'Rechecking and installing missing tools',
        'restore-backup': 'Verifying the guest, restoring data and starting the desktop',
        'check-backup': 'Checking the private backup against the source version, without unpacking',
        resume: 'Verifying the guest and continuing the first install', backup: 'Stopping the desktop, verifying and exporting a private backup',
        'verify-bundle': 'Verifying the ARM64 desktop bundle offline', 'download-bundle': 'Downloading and verifying the ARM64 desktop bundle',
        'change-egress': 'Changing egress and checking local isolation', 'restore-egress': 'Restoring the previous egress',
        resources: 'Sampling workspace CPU and memory', stop: 'Stopping the workspace', 'check-egress': 'Checking the independent egress'};
    alert.messageText = labels[action];
    alert.informativeText = 'This may take a few minutes. Hiding this notice does not interrupt the operation. Do not start it again.';
    const indicator = $.NSProgressIndicator.alloc.initWithFrame($.NSMakeRect(0, 0, 320, 18));
    indicator.indeterminate = true;
    indicator.startAnimation(null);
    alert.accessoryView = indicator;
    alert.addButtonWithTitle('Hide notice');
    return alert;
}

function selectBundle(download) {
    const folder = $.NSOpenPanel.openPanel;
    folder.canChooseDirectories = true;
    folder.canChooseFiles = false;
    folder.canCreateDirectories = download;
    folder.allowsMultipleSelection = false;
    folder.prompt = download ? 'Check download size' : 'Verify offline';
    folder.message = download ? 'Choose an empty folder or the ARM64 download folder used before. Local files and free space are checked first; nothing downloads until you confirm.' :
        'Choose the ARM64 full offline bundle folder. Verify only: no network, no guest created.';
    return folder;
}

function toolsPlan(stage, summary) {
    const alert = $.NSAlert.alloc.init;
    const install = stage === 'install';
    alert.messageText = install ? 'Allow Homebrew to install tools?' : 'Allow Homebrew to query versions?';
    alert.informativeText = summary + (install ? '\nThe command-line tools above and their dependencies will be downloaded over the Mac\'s network and installed. Shared dependencies and command links may change. Versions are whatever Homebrew actually installs. No guest is created.' :
        '\nUses the local /opt/homebrew/bin/brew to query package information, which may use the network and write caches. Continue only if you trust this Homebrew setup. You will be asked again before installing.');
    alert.addButtonWithTitle('Cancel');
    alert.addButtonWithTitle(install ? 'Agree and install' : 'Agree and query');
    return alert;
}

function downloadPlan(summary, ready) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = ready ? 'Prepare the ARM64 offline bundle?' : 'Not enough space in the download folder';
    alert.informativeText = summary + (ready ? '\nAfter you confirm, missing public files are fetched over the Mac\'s network. No guest is created.' : '');
    alert.addButtonWithTitle(ready ? 'Cancel' : 'Back');
    if (ready) alert.addButtonWithTitle('Agree and download');
    return alert;
}

function confirmRestore(retry) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = retry ? 'Continue restoring into the original guest?' : 'Create a separate workspace from backup?';
    alert.informativeText = (retry ? 'Only continues the interrupted task for the same backup. ' : 'Creates a dedicated guest with 3 CPUs and 4 GiB of memory. System initialization may use the network. ') +
        'Use only a backup you trust. Private data is copied into the local guest, the backup\'s egress configuration is reused, and the desktop is started. Make sure the old workspace is stopped. The browser is not opened and no account is signed in automatically.';
    alert.addButtonWithTitle('Cancel');
    alert.addButtonWithTitle('Restore and start desktop');
    return alert;
}

function backupFile(restore) {
    const chooser = $.NSOpenPanel.openPanel;
    chooser.canChooseDirectories = false;
    chooser.canChooseFiles = true;
    chooser.allowsMultipleSelection = false;
    chooser.resolvesAliases = false;
    chooser.prompt = restore ? 'Choose backup' : 'Verify offline';
    chooser.message = restore ? 'Choose a .tar backup you kept safe, under its original name. Same-version source and an ARM64 offline bundle are also needed. You will be asked to confirm the restore after the check.' :
        'Choose only a .tar backup you exported and kept safe, under its original name. It is read and checked locally only: not unpacked, restored or uploaded.';
    return chooser;
}

function backupFolder() {
    const folder = $.NSOpenPanel.openPanel;
    folder.canChooseDirectories = true;
    folder.canChooseFiles = false;
    folder.canCreateDirectories = true;
    folder.allowsMultipleSelection = false;
    folder.prompt = 'Stop desktop and export';
    folder.message = 'Save your work and quit apps first. The backup is not encrypted and includes the proxy key, browser, account and keyring data. Choose only a private local folder, not cloud storage or a shared folder. The desktop is not restarted after export.';
    return folder;
}

function run(args) {
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    if (args[0] === 'tools' && ['query', 'install'].includes(args[1])) {
        app.activateIgnoringOtherApps(true);
        const choice = Number(toolsPlan(args[1], args[2]).runModal);
        return choice === Number($.NSAlertSecondButtonReturn) ? args[1] : 'cancel';
    }
    if (args[0] === 'confirm-restore') {
        app.activateIgnoringOtherApps(true);
        const choice = Number(confirmRestore(args[1] === 'retry').runModal);
        return choice === Number($.NSAlertSecondButtonReturn) ? 'restore' : 'cancel';
    }
    if (args[0] === 'download-plan') {
        app.activateIgnoringOtherApps(true);
        const ready = args[2] === 'ready';
        const choice = Number(downloadPlan(args[1], ready).runModal);
        return ready && choice === Number($.NSAlertSecondButtonReturn) ? 'download' : 'cancel';
    }
    if (args[0] === 'folder') {
        app.activateIgnoringOtherApps(true);
        const folder = args[1] === 'backup' ? backupFolder() : ['check-backup', 'restore-backup'].includes(args[1]) ?
            backupFile(args[1] === 'restore-backup') : selectBundle(args[1] === 'download-bundle');
        if (Number(folder.runModal) !== Number($.NSModalResponseOK)) return 'null';
        return JSON.stringify(ObjC.unwrap(folder.URL.path));
    }
    if (args[0] === 'progress') {
        app.activateIgnoringOtherApps(true);
        progress(args[1]).runModal;
        return;
    }
    const options = args.slice(1);
    const connected = options.includes('disconnect');
    if (!connected) app.activateIgnoringOtherApps(true);
    const form = dashboard(JSON.parse(args[0]), options);
    while (true) {
        const execute = Number(form.alert.runModal) === Number($.NSAlertFirstButtonReturn);
        const action = execute ? options[Number(form.menu.indexOfSelectedItem)] : connected ? 'disconnect' : 'close';
        if (!['check-egress', 'stop', 'disconnect', 'restore-egress', 'resume', 'open-links'].includes(action)) return action;
        const confirm = $.NSAlert.alloc.init;
        confirm.messageText = action === 'disconnect' ? 'Disconnect the browser desktop?' :
            action === 'stop' ? 'Stop the dedicated guest and keep data?' : 'Allow a public network check this time?';
        confirm.informativeText = action === 'disconnect' ? 'It will not disconnect while apps are running. The guest keeps running after disconnecting.' :
            action === 'stop' ? 'Save your work and quit apps first.' :
            'Isolation is verified first, then api.ipify.org is queried through the proxy, and a direct connection to 1.1.1.1:443 is tested to confirm it is blocked.';
        if (action === 'open-links') {
            confirm.messageText = 'Allow experimental link forwarding for this desktop connection?';
            confirm.informativeText = 'Use synthetic data only; do not sign in to real accounts. The desktop panel can manually connect the internal Chrome and Claude and forward limited claude.ai links and experimental callbacks. Forwarding does not start automatically, and the Mac browser does not receive links.';
        }
        if (action === 'restore-egress') {
            confirm.messageText = 'Restore the previous egress and restart services?';
            confirm.informativeText = 'Save your work first. The current egress configuration is not kept after restoring. The public network is not tested automatically.';
        }
        if (action === 'resume') {
            confirm.messageText = 'Continue the first install in the original guest?';
            confirm.informativeText = 'Make sure the original operation has ended. The original guest is started if needed, existing configuration and import folder are reused, and no guest is created or deleted.';
        }
        confirm.addButtonWithTitle('Cancel');
        confirm.addButtonWithTitle('Continue');
        if (Number(confirm.runModal) === Number($.NSAlertSecondButtonReturn)) return action;
    }
}
