"""Local, allowlisted workspace snapshots and an on-demand Mac control window."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys

import bundle_check
import harbor
import launch_result
import private_check
import probe_host

SCRIPT = Path(__file__).resolve().parents[1] / 'mac/Dashboard.js'
BREW = Path('/opt/homebrew/bin/brew')
RESOURCE_SAMPLES = 3
OPEN_FAILURES = ('cancelled', 'configuration', 'identity', 'certificate', 'firewall', 'policy', 'services',
                 'desktop', 'connection', 'busy', 'timeout', 'unconfirmed')


def missing_tools(report):
    blockers = set(report.get('blockers', []))
    if (report['vm'] != 'absent' or report['busy'] or not blockers
            or not blockers <= {'colima_missing', 'docker_missing'}):
        return ()
    return tuple(name for name in ('colima', 'docker') if name + '_missing' in blockers)


def run_brew(arguments, timeout):
    env = dict(HOME=str(Path.home()), PATH='/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin',
               HOMEBREW_NO_AUTO_UPDATE='1', HOMEBREW_NO_INSTALL_CLEANUP='1', HOMEBREW_NO_INSTALL_UPGRADE='1',
               HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK='1', HOMEBREW_NO_ANALYTICS='1', NONINTERACTIVE='1')
    output = subprocess.PIPE if arguments[0] == 'info' else subprocess.DEVNULL
    return subprocess.run([str(BREW), *arguments], env=env, cwd='/', stdin=subprocess.DEVNULL,
                          stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=timeout).stdout


def tool_versions(names):
    result = json.loads(run_brew(['info', '--json=v2', '--formula', *names], 90))
    versions = {}
    for item in result['formulae']:
        name = item['name']
        version = item['versions']['stable']
        if (name not in names or name in versions or item['tap'] != 'homebrew/core' or item['installed'] != []
                or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', version) or len(version) > 32):
            raise ValueError('Unexpected formula')
        versions[name] = version
    if set(names) != versions.keys():
        raise ValueError('Incomplete tool plan')
    return versions


def confirm_tools(stage, summary):
    command = ['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), 'tools', stage, summary]
    result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return result.stdout.strip() == stage.encode()


def prepare_tools(report, state):
    names = missing_tools(report)
    if not names or not BREW.is_file() or not os.access(BREW, os.X_OK):
        return 'manual'
    if not confirm_tools('query', '、'.join(names)):
        return None
    with progress('query-tools'):
        versions = tool_versions(names)
    if 'colima' in versions and versions['colima'] != '0.10.3':
        return 'incompatible'
    summary = '、'.join(f'{name} {versions[name]}' for name in names)
    if not confirm_tools('install', summary):
        return None
    with progress('install-tools'):
        if (os.path.lexists(state) or set(probe_host.mac_experiment()['blockers']) != set(report['blockers'])
                or tool_versions(names) != versions):
            return 'changed'
        run_brew(['install', '--formula', *names], 1800)
    return 'finished'


def select_folder(action):
    if action not in ('verify-bundle', 'download-bundle', 'backup', 'check-backup', 'restore-backup'):
        raise ValueError('Invalid directory action')
    selection = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), 'folder', action],
                               capture_output=True, stdin=subprocess.DEVNULL, check=True)
    selected = json.loads(selection.stdout)
    if selected is None:
        return None
    if not isinstance(selected, str) or not selected:
        raise ValueError('Invalid selection')
    return Path(selected)


def confirm_restore(retry):
    command = ['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), 'confirm-restore', 'retry' if retry else 'new']
    result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return result.stdout.strip() == b'restore'


def prepare_files(action, state):
    if action not in ('verify-bundle', 'download-bundle'):
        raise ValueError('Invalid preparation action')
    folder = select_folder(action)
    if folder is None:
        return None
    if (not folder.is_absolute() or not folder.is_dir() or folder.resolve() != folder
            or folder.is_relative_to(state) or folder.is_relative_to(harbor.ROOT)):
        raise bundle_check.InvalidBundle('directory')
    if action == 'download-bundle':
        with progress('verify-bundle'):
            plan = bundle_check.download_plan(folder, 'arm64', 'desktop')
        command = ['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), 'download-plan',
                   bundle_check.download_summary(plan), 'ready' if plan['space_ok'] else 'space']
        result = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True)
        if not plan['space_ok'] or result.stdout.strip() != 'download':
            return None
    with progress(action):
        if action == 'download-bundle':
            lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                command = [sys.executable, '-B', str(harbor.ROOT / 'tools/fetch_images.py'),
                           '--arch', 'arm64', '--with-claude', str(folder)]
                subprocess.run(command, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            except subprocess.CalledProcessError as failure:
                if failure.returncode == 3:
                    raise bundle_check.InvalidBundle('resume_refused') from failure
                raise
            finally:
                os.close(lock)
        bundle_check.verified_files(folder, 'arm64', 'desktop')
    return folder


@contextmanager
def progress(action):
    command = ['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), 'progress', action]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as window:
        try:
            yield
        finally:
            if window.poll() is None:
                window.terminate()


def app_state(name, app, sessions):
    if not isinstance(app, dict) or not isinstance(sessions, list):
        return 'unverified'
    if 'harbor-native-' + name not in sessions:
        return 'absent' if app.get('state') == 'absent' else 'unverified'
    checks = app.get('checks')
    if not isinstance(checks, dict) or checks.get('desktop_ready') is not True:
        return 'unverified'
    if name == 'chrome' and app.get('first_run') is True and app.get('state') == 'awaiting_consent':
        return 'awaiting_consent'
    required = ('window', 'renderer_isolation', 'first_run_clear' if name == 'chrome' else 'keyring_unlocked')
    if (app.get('state') == 'ready' and app.get('passed') is True
            and all(checks.get(key) is True for key in required) and all(value is True for value in checks.values())
            and (name != 'chrome' or app.get('first_run') is False)):
        return 'ready'
    return 'unverified'


def snapshot(vm, busy=False, status=None, probe=None):
    report = dict(schema=1, vm=vm, busy=busy, services='unverified', desktop='unchecked',
                  chrome='unverified', claude='unverified', egress='unchecked', login='unknown')
    if (vm != 'running' or not isinstance(status, dict) or status.get('command') != 'status'
            or status.get('ok') is not True):
        return report
    services = status.get('services')
    if not isinstance(services, dict) or set(services) != set(harbor.SERVICES):
        return report
    report['services'] = 'running' if all(value == 'running' for value in services.values()) else 'incomplete'
    if all(value == 'exited' for value in services.values()):
        report['services'] = 'stopped'
    if status.get('egress_change') in ('none', 'previous', 'pending'):
        report['egress_change'] = status['egress_change']
    if report['services'] == 'running' and report.get('egress_change') != 'pending':
        report['desktop'] = 'ready' if probe() is True else 'failed'
    apps = status.get('native_apps')
    if isinstance(apps, dict):
        for name in ('chrome', 'claude'):
            report[name] = app_state(name, apps.get(name), status.get('native_sessions'))
    failures = status.get('last_failures')
    if isinstance(failures, dict):
        for name in launch_result.APP_NAMES:
            reason = failures.get(name)
            if report[name] == 'absent' and isinstance(reason, str) and reason in launch_result.REASONS:
                report.setdefault('last_failures', {})[name] = reason
    return report


def resource_snapshot(output):
    result = json.loads(output)
    if (not isinstance(result, dict) or result.get('command') != 'resources' or result.get('ok') is not True
            or result['resources']['samples'] != RESOURCE_SAMPLES):
        raise ValueError('Incomplete resource sample')
    summary = result['resources']['summary']
    if not isinstance(summary, dict):
        raise ValueError('Invalid resource summary')
    apps = [name for name in launch_result.APP_NAMES if name in summary]
    if (set(summary) != {*harbor.SERVICES, 'workspace', 'host', *apps}
            or result['native_sessions'] != ['harbor-native-' + name for name in apps]):
        raise ValueError('Unexpected resource scope')
    values = {}
    for name in ('workspace', 'host', *apps):
        row = summary[name]
        memory = row['memory_bytes']['median']
        peak = row['memory_bytes']['peak']
        cpu = row['cpu_percent']['median'] if name != 'host' else 0
        if (not all(type(value) in (int, float) and 0 <= value < 2**53
                    for value in (memory, peak, cpu)) or peak < memory):
            raise ValueError('Invalid resource value')
        values[name] = {'mib': round(memory / 2**20)}
        if name != 'host':
            values[name]['cpu'] = round(cpu, 1)
        if name == 'workspace':
            values[name]['peak_mib'] = round(peak / 2**20)
    return values


def request(args, action):
    return argparse.Namespace(**{**vars(args), 'action': action, 'setup_dialog': action == 'open',
                                 'managed': action in ('open', 'resume', 'stop', 'resources', 'backup', 'check-egress',
                                                       'change-egress', 'restore-egress', 'restore-backup')})


def inspect_workspace(args, execute, error):
    try:
        return execute(request(args, 'diagnose'))
    except (error, ValueError, OSError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
        return snapshot('unverified')


def egress_snapshot(args, execute, error):
    try:
        result = execute(args)
    except (error, ValueError, OSError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as failure:
        reason = getattr(failure, 'reason', None)
        if isinstance(reason, str) and reason in ('local', 'direct', 'proxy', 'mismatch'):
            return {'egress': 'failed', 'egress_detail': reason}
    else:
        if result in ('matched', 'unspecified'):
            return {'egress': 'passed', 'egress_detail': result}
    return {'egress': 'failed', 'egress_detail': 'unconfirmed'}


def actions(report):
    options = ['refresh', 'copy']
    if report.get('open_failure') not in (None, 'cancelled', 'configuration'):
        return options
    if report.get('installation'):
        if report['installation'] == 'restore_pending' and not report['busy'] and not report.get('blockers'):
            options.append('restore-backup')
        if report['installation'] == 'interrupted' and not report['busy']:
            options.append('resume')
        return options
    idle = not report['busy'] and report['chrome'] == report['claude'] == 'absent'
    phase = report.get('egress_change')
    if phase == 'pending':
        return options + (['restore-egress'] if idle else [])
    if not report['busy'] and report['vm'] in ('absent', 'stopped', 'running'):
        options.append('check-backup')
    if report['vm'] == 'absent' and not report['busy']:
        if missing_tools(report):
            options.insert(0, 'prepare-tools')
        options.extend(['verify-bundle', 'download-bundle'])
        if not report.get('blockers'):
            options.append('restore-backup')
    if not report['busy'] and not report.get('blockers') and (
            report['vm'] in ('absent', 'stopped') or report['services'] != 'unverified'):
        options.insert(0, 'open')
    if report['desktop'] == 'ready':
        options.extend(['resources', 'check-egress'])
    if idle:
        if report['desktop'] == 'ready' and phase in ('none', 'previous') and 'open' in options:
            options.append('open-links')
        if phase in ('none', 'previous'):
            options.append('backup')
        if phase in ('none', 'previous') and report['desktop'] == 'ready':
            options.append('change-egress')
        if phase == 'previous':
            options.append('restore-egress')
        options.append('stop')
    return options


def choose(report, session=None):
    options = actions(report)
    if session:
        options = [item for item in options if item in ('refresh', 'copy', 'resources', 'check-egress')]
        if session.browser:
            options.insert(0, 'reopen')
            options.insert(1, 'viewer')
        options.append('disconnect')
    command = ['/usr/bin/osascript', '-l', 'JavaScript', str(SCRIPT), json.dumps(report), *options]
    with subprocess.Popen(command, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as window:
        try:
            if session:
                while True:
                    readable, _, _ = select.select([window.stdout, session.panel.stdout], [], [])
                    if session.panel.stdout in readable and not session.receive():
                        return 'ended'
                    if window.stdout in readable:
                        break
            action = window.stdout.read().strip()
            if window.wait():
                raise ValueError('Dashboard unavailable')
        finally:
            if window.poll() is None:
                window.terminate()
    if action not in options and not (action == 'close' and not session):
        raise ValueError('Unexpected dashboard action')
    return action


def manage(args, execute, error, session=None):
    refused = False
    change = None
    prepared = None
    failed_resume = False
    backup_result = None
    restore_result = None
    tools_result = None
    while True:
        print('Checking the local workspace, without probing the public network…', flush=True)
        report = inspect_workspace(args, execute, error)
        if tools_result:
            ready = tools_result == 'finished' and report['vm'] == 'absent' and not report.get('blockers')
            report['tools_result'] = 'ready' if ready else tools_result
            tools_result = None
        if restore_result:
            report['restore_result'] = restore_result
            restore_result = None
        if backup_result:
            report['backup'] = backup_result
            backup_result = None
        if failed_resume:
            report['resume_failed'] = True
            failed_resume = False
        if prepared and report['vm'] == 'absent':
            report['bundle'] = 'verified'
        else:
            prepared = None
        if change:
            report['egress_result'] = change
            change = None
        if refused:
            report['disconnect_refused'] = True
            refused = False
        while True:
            try:
                action = choose(report, session)
            except KeyboardInterrupt:
                if not session:
                    raise
                action = 'disconnect'
            if action in ('close', 'ended'):
                return
            if action != 'copy':
                report.pop('backup_check', None)
                report.pop('restore_result', None)
            if action == 'prepare-tools':
                try:
                    tools_result = prepare_tools(report, args.state_dir)
                except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                    tools_result = 'unconfirmed'
                break
            if action == 'restore-backup':
                try:
                    archive = select_folder(action)
                    if archive is None:
                        continue
                    folder = prepared or select_folder('verify-bundle')
                    if folder is None:
                        continue
                    restore = request(args, action)
                    restore.retry = report.get('installation') == 'restore_pending'
                    restore.archive, restore.offline = archive, folder
                    result = execute(restore)
                    if result is None:
                        continue
                    restore_result = result
                except bundle_check.InvalidBundle as failure:
                    prepared = None
                    report['bundle'] = failure.component
                    continue
                except (error, ValueError, OSError, subprocess.SubprocessError):
                    restore_result = 'unconfirmed'
                break
            if action == 'check-backup':
                try:
                    archive = select_folder(action)
                    if archive is not None:
                        with progress(action):
                            report['backup_check'] = private_check.check(harbor.ROOT, archive)
                except (OSError, ValueError, subprocess.SubprocessError):
                    report['backup_check'] = 'unconfirmed'
                continue
            if action in ('verify-bundle', 'download-bundle'):
                try:
                    folder = prepare_files(action, args.state_dir)
                    if folder:
                        prepared = folder
                        break
                except bundle_check.InvalidBundle as failure:
                    prepared = None
                    report['bundle'] = failure.component
                except (OSError, ValueError, subprocess.SubprocessError):
                    prepared = None
                    report['bundle'] = 'download_failed' if action == 'download-bundle' else 'directory'
                continue
            if action == 'backup':
                try:
                    folder = select_folder(action)
                    if folder is None:
                        continue
                    backup = request(args, action)
                    backup.destination = folder
                    backup_result = 'verified' if execute(backup) is True else 'unconfirmed'
                except (error, ValueError, OSError, subprocess.SubprocessError):
                    backup_result = 'unconfirmed'
                break
            if action in ('reopen', 'viewer'):
                if not session.reopen(isolated=action == 'viewer'):
                    report['reopen_failed'] = True
                continue
            if action == 'disconnect':
                if session.disconnect():
                    return
                refused = True
                break
            if action == 'copy':
                diagnostic = {key: value for key, value in report.items() if key != 'resources'}
                subprocess.run(['/usr/bin/pbcopy'], input=json.dumps(diagnostic).encode(), check=True)
                continue
            if action == 'resources':
                try:
                    report['resources'] = resource_snapshot(execute(request(args, action)))
                except (error, ValueError, OSError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
                    report['resources'] = 'failed'
                continue
            if action == 'check-egress':
                report.pop('egress_result', None)
                print('Checking egress, please wait for the result…', flush=True)
                report.update(egress_snapshot(request(args, action), execute, error))
                continue
            if action in ('open', 'open-links'):
                report.pop('open_failure', None)
                opening = request(args, 'open')
                opening.allow_links = action == 'open-links'
                opening.prepared = prepared
                try:
                    execute(opening)
                except bundle_check.InvalidBundle as failure:
                    prepared = None
                    report['bundle'] = failure.component
                    continue
                except (error, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as failure:
                    reason = getattr(failure, 'reason', None)
                    if isinstance(failure, BlockingIOError):
                        reason = 'busy'
                    elif isinstance(failure, (TimeoutError, subprocess.TimeoutExpired)):
                        reason = 'timeout'
                    if not isinstance(reason, str) or reason not in OPEN_FAILURES:
                        reason = 'unconfirmed'
                    if reason not in ('cancelled', 'configuration'):
                        report = snapshot('unverified')
                    report['open_failure'] = reason
                    continue
                break
            if action == 'resume':
                try:
                    execute(request(args, action))
                except (error, ValueError, OSError, subprocess.SubprocessError):
                    failed_resume = True
                break
            if action in ('change-egress', 'restore-egress'):
                try:
                    if execute(request(args, action)):
                        change = 'replaced' if action == 'change-egress' else 'restored'
                except (error, ValueError, OSError, subprocess.SubprocessError):
                    change = 'unconfirmed'
                break
            if action == 'stop':
                execute(request(args, action))
            break
