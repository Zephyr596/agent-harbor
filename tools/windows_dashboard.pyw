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
    'linux_x64': 'Linux x86_64', 'wsl2_kernel': 'WSL 2 内核标识', 'ubuntu_24_04': 'Ubuntu 24.04',
    'regular_user': '非 root 用户和组', 'python_310': 'Python 3.10+', 'root_ext4': 'ext4 根目录',
    'no_shared_mounts_seen': '未发现共享挂载', 'no_windows_interop_seen': '未发现 Windows 互操作入口',
    'systemd': 'systemd 初始化', 'disk_10_gib': '至少 10 GiB 空间', 'docker_cli': 'Docker 客户端文件',
    'docker_socket': '本地 Docker 套接字文件', 'curl': 'curl 文件',
}
ENGINE_LABELS = {
    'engine_linux_x64': 'Linux x64 引擎', 'guest_kernel_match': '引擎与客机内核一致',
    'local_data_root': '默认数据目录', 'no_containers': '无其他容器',
    'seccomp_default': '内置 seccomp 配置', 'compose_version': 'Compose 版本查询',
}
ERRORS = {
    'session_busy': '已有工作区操作。请返回原窗口，等待结束，不要重复启动。',
    'recovery_unconfirmed': '无法确认恢复状态。请先核对原窗口、专用引擎和目录，勿覆盖或自动重试。',
    'port_unavailable': '客机回环端口 3001 不可用。请检查原有会话，不要停止其他服务或开放端口。',
    'profile_missing': '未找到该模式的工作区。确认离线或联网选择及专用用户；首次使用请选择新建。',
    'profile_exists': '已有同版工作区，未覆盖。确认来源可信后请选择对应的「重开」操作。',
    'profile_unsafe': '工作区目录或权限异常。请检查符号链接、挂载和归属，不要强行接管。',
    'profile_unconfirmed': '无法核对已有工作区。请检查原版源码、原出口参数和首次创建记录，不要删除或覆盖。',
    'session_unconfirmed': '未确认工作区启动、停机或保留结果。检查专用引擎、端口与工作区目录，勿覆盖或自动重试。',
    'connected_unconfirmed': '未确认联网工作区。核对客机、出口设置、Chrome 和停机状态。首次检查失败也可能已保留目录，不要覆盖或自动重试。',
    'desktop_unconfirmed': '未确认桌面、回环证书或清理结果。请关闭预览页面，核对专用引擎、3001 端口和任务状态。不要自动重试或跳过证书警告。',
    'egress_lab_unconfirmed': '未确认出口演练或清理完成。请核对专用引擎、磁盘空间和任务状态，不要自动重试或批量删除。',
    'architecture': '目录里已有其他架构的文件，请为 amd64 选择单独的目录。',
    'requires_windows_x64': '客机检查仅适用于 Windows x64。', 'wsl_missing': '未找到系统 WSL 工具。请在「工作区」页选择「没有 WSL？安装指南」。',
    'dedicated_guest_missing': '未找到唯一的 AgentHarbor-Lab。请在「工作区」页选择「准备专用环境」，或见 docs/WINDOWS.md。请勿改名接管日常环境。',
    'distro_exists': '已有 AgentHarbor-Lab，未改动。请用「查看实验环境状态」检查它，不要重复准备。',
    'import_directory': '请选择项目外、本机固定磁盘上的空闲目录，且其中没有 AgentHarbor-Lab 子目录。',
    'import_space': '目录所在磁盘可用空间不足 16 GiB，未下载或注册。',
    'image_unconfirmed': 'Ubuntu 镜像大小或 SHA-256 与固定值不符，已丢弃，未注册。请检查网络或代理是否篡改下载。',
    'import_unconfirmed': '未确认注册结果。请在 PowerShell 用 wsl --list --verbose 核对，不要重复准备。',
    'provision_failed': 'AgentHarbor-Lab 已注册但未完成配置（常见原因：WSL 内无法联网下载软件包）。确认原任务结束后，可在 PowerShell 执行 wsl --unregister AgentHarbor-Lab（会删除该环境全部数据）再重新准备。',
    'probe_incomplete': '未取得完整诊断。请检查 WSL 及专用环境，不要重复启动。',
    'engine_unconfirmed': '无法确认本地引擎。请核对专用环境内的服务、套接字归属和访问权限，不要使用共享引擎或提权。',
    'trial_incomplete': '未确认传输完成。请先检查专用环境、磁盘空间和临时目录，不要自动重试。',
    'engine_not_empty': '专用引擎已有容器或镜像，未导入测试镜像。请勿清理日常环境。',
    'container_unconfirmed': '未确认隔离测试或清理完成。请检查专用引擎的容器和镜像，不要自动重试或批量删除。',
    'firewall_unconfirmed': '未确认共享防火墙、回环连接或清理完成。请核对专用引擎、3001 端口及任务状态，不要开放端口或自动重试。',
    'loopback_unconfirmed': '未确认本机连接。请核对专用环境、回环转发和 3001 端口占用，不要开放防火墙或停止其他服务。',
    'resume_refused': '服务器拒绝续传，已丢弃该文件的残片。请重新选择同一目录下载，完整文件会复用。',
    'directory': '请选择项目外的独立目录。', 'base': '基础镜像或防火墙制品不完整。',
    'chrome': '内部 Chrome 安装包缺失或损坏。', 'download_incomplete': '下载未完成。检查网络、权限和空间，确认原任务已结束后选择同一目录续传。',
}


def summary(report):
    if 'error' in report:
        if report['error'] == 'session_unconfirmed' and report.get('stage') in workspace.SESSION_STAGES:
            stage = report['stage']
            advice = {
                'wake': '检查专用环境的启动状态、普通用户和 Docker 服务。可能已唤醒，不要重复启动。',
                'cache': '缓存缺失、占用或校验未通过。请改选「每次传输」，不要覆盖缓存。',
                'configuration': '检查密钥格式、代理与 DNS 端口、时区及原配置。',
                'images': '检查离线包和客机可用空间。',
                'isolation': '检查桌面服务和防火墙，不要放宽隔离策略。',
                'chrome': '检查 Chrome 离线层、版本、代理策略和 PRoot 支持。',
                'egress': '核对代理、隧道 DNS 和预期出口；不要切换到直连。',
                'window': '未确认 Chrome 窗口或首次提示，不要登录。',
                'https': '检查本机回环 3001 和证书，不要跳过警告。',
                'stop': '未确认停机或保留结果，不要清空引擎或目录。',
            }.get(stage, '请核对环境和工作区状态。')
            return f'未确认：{workspace.SESSION_STAGES[stage]}。{advice} 确认原任务结束后使用「恢复检查」，勿自动重试。'
        return ERRORS.get(report['error'], '未能完成操作。')
    if 'recovery' in report:
        states = report['recovery']
        labels = {'missing': '未找到，首次使用才新建', 'templates_match': '同版记录匹配，可信时可重开',
                  'identity_present': '有记录，重开需核对原版本和出口设置',
                  'profile_unsafe': '目录或权限异常，勿接管', 'profile_unconfirmed': '身份未确认，勿覆盖'}
        return '离线：' + labels[states['offline']] + '。联网：' + labels[states['connected']] + '。未启动桌面。'
    if 'session' in report:
        receipt = report['session']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('workspace') in ('create', 'resume')
                and receipt.get('stopped') is True and receipt.get('retained') is True):
            if 'egress' in receipt or 'chrome' in receipt:
                if receipt.get('egress') is not True or receipt.get('chrome') not in ('window', 'awaiting_consent'):
                    return ERRORS['connected_unconfirmed']
                return '联网工作区已停机并保留。启动时出口和 Chrome 窗口检查通过，未验证登录。'
            return '离线工作区已停机。文件和桌面设置保留在专用客机，请使用同版源码和离线包重新打开。'
        return ERRORS['session_unconfirmed']
    if 'desktop_trial' in report:
        receipt = report['desktop_trial']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('desktop') is True
                and receipt.get('cleaned') is True):
            if 'chrome' in receipt:
                if receipt['chrome'] == 'awaiting_consent':
                    return '内部 Chrome 已显示首次启动提示，未接受条款。临时桌面已清理，未登录。'
                if receipt['chrome'] == 'window':
                    return '已核对内部 Chrome 版本、代理策略和窗口。临时桌面已清理，未验证联网或登录。'
                return ERRORS['desktop_unconfirmed']
            return '临时桌面已结束。隔离检查和本机 HTTPS 页面核对通过，测试资源已清理。未验证视频、应用或账号。'
        return ERRORS['desktop_unconfirmed']
    if 'egress_lab' in report:
        receipt = report['egress_lab']
        if (report.get('ok') is True and isinstance(receipt, dict) and receipt.get('cleaned') is True
                and receipt.get('phases') == workspace.wsl_guest_probe.PHASES):
            return '七阶段演练通过，测试资源已清理。内部代理和隧道 DNS 可用，故障期间未回退直连。未验证真实公网出口或桌面。'
        return ERRORS['egress_lab_unconfirmed']
    if report.get('firewall') is True:
        if all(report.get(key) is True for key in ('ok', 'loopback', 'cleaned')):
            return '共享防火墙测试通过：已核对规则、TCP DNS 直连拒绝和本机回环连接，测试资源已清理。尚未验证代理或桌面。'
        return ERRORS['firewall_unconfirmed']
    if report.get('container') is True:
        if report.get('ok') is True and report.get('cleaned') is True:
            return '离线镜像已导入，禁网容器隔离检查通过，已确认容器和镜像清单为空。尚未部署桌面。'
        return ERRORS['container_unconfirmed']
    if report.get('provisioned') is True:
        if report.get('ok') is True and report.get('registered') is True:
            return '专用环境 AgentHarbor-Lab 已创建并配置（Ubuntu 24.04、本地 Docker、普通用户 harbor），当前已停止。下一步：准备离线包，然后新建工作区并勾选「允许本次唤醒」。'
        return ERRORS['provision_failed']
    if report.get('ok') is True and report.get('loopback') is True:
        return '本机已收到专用环境的测试数据，临时监听已结束。尚未验证桌面、浏览器和独立出口。'
    if report.get('ok') is True and 'trial' in report:
        return '离线包已在客机临时目录逐项核验并清理。没有导入镜像或安装桌面。'
    if report.get('ok') is True:
        return 'amd64 底座和内部 Chrome 已校验。尚未安装工作空间。'
    if report.get('guest') == 'stopped':
        return '专用环境已停止，未进行客机检查。新建或重开时可勾选「允许本次唤醒」。'
    if 'checks' not in report:
        return '专用环境正在运行。如要检查系统条件，请选择「检查实验环境」。'
    labels = LABELS | ENGINE_LABELS if report.get('engine_checked') is True else LABELS
    failed = [key for key in labels if report['checks'].get(key) is not True]
    if failed:
        advice = '请核对专用环境的系统和依赖版本，不要改动日常环境。'
        if {'no_shared_mounts_seen', 'no_windows_interop_seen', 'root_ext4'} & set(failed):
            advice = '请检查专用环境是否共享了 Windows 文件、互操作或外部引擎，不要传入资料。'
        elif 'regular_user' in failed:
            advice = '请确认专用发行版默认使用普通用户，不要以 root 运行。'
        elif 'no_containers' in failed:
            advice = '请检查原任务，勿批量清理已有容器。'
        elif {'docker_cli', 'docker_socket', 'compose_version', 'systemd'} & set(failed):
            advice = '需要由 systemd 管理的专用本地 Docker 和 Compose。不要开放套接字或借用共享引擎。'
        return '以下条件未确认，请停止部署：\n' + '、'.join(labels[key] for key in failed) + '。' + advice
    if report.get('engine_checked') is True:
        return '引擎初筛通过。尚未验证实际隔离和浏览器连接，不可据此开始部署。'
    return '基础条件通过。可单独选择「检查专用引擎」，尚未连接 Docker。'


def proxy_dialog(root, mode):
    import tkinter as tk
    from tkinter import messagebox, ttk

    dialog = tk.Toplevel(root)
    dialog.title('独立出口 · Shadowsocks-2022 / IPv4 TCP')
    dialog.transient(root)
    panel = ttk.Frame(dialog, padding=16)
    panel.grid()
    fields = [('EGRESS_SERVER_IP', '代理 IPv4', ''), ('EGRESS_SERVER_PORT', '代理端口', '28443'),
              ('SS_PASSWORD', '16 字节 Base64 密钥', ''), ('DNS_UPSTREAM_IP', '隧道 DNS IPv4', '1.1.1.1'),
              ('DNS_UPSTREAM_PORT', 'DNS TCP 端口', '53'), ('SANDBOX_TZ', '显示时区', 'Etc/UTC'),
              ('EXPECTED_EGRESS_IP', '预期出口 IPv4（可选）', '')]
    entries = {}
    for index, (key, label, default) in enumerate(fields):
        ttk.Label(panel, text=label).grid(row=index, column=0, sticky='w', pady=4)
        entry = ttk.Entry(panel, width=32, show='*' if key == 'SS_PASSWORD' else '', exportselection=False)
        entry.insert(0, default)
        entry.grid(row=index, column=1, padx=6)
        entries[key] = entry
    text = ('新建独立目录并安装内部 Chrome。' if mode == 'create' else '加载原有桌面和启动程序。除密钥外请填写首次配置。')
    ttk.Label(panel, wraplength=400, text=text + '仅限可信的专用客机。启动会联网，通过代理查询 api.ipify.org，'
              '并测试直连 1.1.1.1:443 是否被阻断。Chrome 进程沙箱未启用，不要登录。密钥每次输入，异常中断可能残留配置。').grid(
                  row=len(fields), columnspan=2, pady=12)
    settings = {}

    def submit():
        values = {key: entry.get() for key, entry in entries.items()}
        try:
            workspace.wsl_guest_probe.validate_proxy(values)
        except ValueError:
            messagebox.showerror('配置无效', '检查 IPv4、端口、密钥和时区。代理端口不能是 53。', parent=dialog)
            return
        settings.update(values)
        entries['SS_PASSWORD'].delete(0, 'end')
        dialog.destroy()

    ttk.Button(panel, text='取消', command=dialog.destroy).grid(row=len(fields) + 1, column=0)
    ttk.Button(panel, text='确认联网检查并启动', command=submit).grid(row=len(fields) + 1, column=1)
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
    root.title('Agent Harbor · Windows 实验')
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.grid()
    ttk.Label(panel, text='本机工作空间', font=('Microsoft YaHei UI', 16, 'bold')).grid(row=0, sticky='w')
    ttk.Label(panel, text='仅用于专用实验环境，不可登录账号。工作区保留数据，临时桌面不保留。').grid(row=1, pady=10)
    result = tk.StringVar(value='第一次使用？先准备 WSL 2，再选择「准备专用环境」和「下载或补齐离线包」。')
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
        if messagebox.askokcancel('停止工作区', '请先保存文件。停止桌面和所有任务并保留工作区？', default='cancel'):
            stop_button.state(['disabled'])
            viewer_button.state(['disabled'])
            result.set('正在停机并核对保留结果，请等待结束。')
            progress.start()
            stop.set()

    def show_viewer(process, certificate):
        if not desktop_viewer.launch(3001, certificate, process):
            messagebox.showerror('无法打开桌面', '请核对连接和系统安装的 Edge 或 Chrome。不要跳过证书警告。')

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
                    text += ' 已校验并保留公开底座缓存。' if cache == 'save' else ' 本次未重传镜像。'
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
            text = ERRORS['session_unconfirmed'] if arguments[0] in ('create', 'resume') else '没有收到有效结果，请确认任务状态。'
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
            status = '出口检查通过，内部 Chrome 已显示窗口或首次启动提示。' if text[1] else '离线工作区已启动。'
            result.set(status + '选择「打开桌面」使用独立 Edge 或 Chrome 窗口。遇证书警告请停止。关窗不会停机。')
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
            if plan['space_ok'] and messagebox.askokcancel('准备 amd64 离线包？',
                    text + '\n确认后可通过本机网络补齐公开镜像和 Chrome。', default='cancel'):
                launch([*arguments, '--confirm'])
                return
            if plan['space_ok']:
                text = '已取消，未下载。'
        result.set(text)
        cache_choice.state(['!disabled'])
        wake_choice.state(['!disabled'])
        for button in buttons:
            button.state(['!disabled'])
        root.protocol('WM_DELETE_WINDOW', root.destroy)

    def start(action, connected=False):
        if action == 'wsl-guide':
            command = 'wsl --install --no-distribution'
            if messagebox.askokcancel('首次安装 WSL 2',
                    '在「以管理员身份运行」的 PowerShell 中执行以下命令，只安装微软的 WSL 组件：\n\n'
                    + command + '\n\n确认后复制命令。如果 Windows 提示重启，先保存工作再重启。'
                    '然后在普通 PowerShell 运行 wsl --status，再重新打开 Harbor，选择「准备专用环境」。'
                    '已启用 WSL 2 时可跳过此步骤。', parent=root):
                root.clipboard_clear()
                root.clipboard_append(command)
                result.set('已复制 WSL 安装命令。请到管理员 PowerShell 执行；如需重启，重启后重新打开 Harbor。')
            return
        arguments = ['desktop', '--' + action] if action in ('preview', 'chrome') else [action]
        cache = None
        if action in ('create', 'resume'):
            cache = (None, 'save', 'reuse')[cache_choice.current()]
            if cache == 'reuse' and action == 'create':
                messagebox.showinfo('新建工作区', '新建需要离线包。请改选「每次传输」或「传输并缓存」。')
                return
        if action == 'prepare-guest':
            folder = filedialog.askdirectory(title='选择存放专用环境的本机目录（项目外，至少 16 GiB 空闲）', mustexist=True)
            if not folder:
                return
            arguments.extend(['--folder', folder])
        elif cache != 'reuse' and arguments[0] in ('download', 'verify', 'trial', 'container', 'firewall', 'egress-lab', 'desktop', 'create', 'resume'):
            folder = filedialog.askdirectory(title='选择项目外的 amd64 离线目录', mustexist=True)
            if not folder:
                return
            arguments.extend(['--folder', folder])
        if connected:
            settings = proxy_dialog(root, action)
            if settings is not None:
                launch(arguments, settings, cache)
            return
        prompts = {
            'prepare-guest': '创建专用 WSL 2 环境 AgentHarbor-Lab？将通过本机网络下载 Canonical 官方 Ubuntu 24.04 WSL 镜像（约 340 MB，核对固定 SHA-256），在所选目录注册，再在其中从固定快照安装 Docker、Compose、Python 和 curl，创建普通用户 harbor，并关闭 Windows 磁盘挂载与互操作。不改动其他发行版或 Docker Desktop。约需 5–15 分钟。若此前没有任何发行版，它可能成为默认发行版。',
            'create': '在 AgentHarbor-Lab 内新建离线工作区并启动桌面？只用空白专用引擎，传入底座和公开模板。停机后保留文件与设置，不支持登录。可能唤醒 WSL，异常中断可能留下资源。',
            'resume': '从 AgentHarbor-Lab 重开同版离线工作区？将载入已保存的桌面配置和文件，可能执行其中的启动程序。仅打开自己信任的工作区，不要登录。可能唤醒 WSL。',
            'chrome': '仅限空白 AgentHarbor-Lab。允许传输完整离线包，在临时桌面安装并启动内部 Chrome 后清理？不打开本机浏览器、不接受条款、不登录。Chrome 进程沙箱未启用。可能唤醒 WSL，中断可能残留资源。',
            'desktop': '仅限空白 AgentHarbor-Lab。允许离线启动临时桌面、代理和防火墙，在 127.0.0.1:3001 核对 HTTPS 页面后清理？不会打开浏览器。可能唤醒 WSL，中断可能残留资源。',
            'preview': '仅限空白 AgentHarbor-Lab。允许离线启动临时桌面、代理和防火墙并打开浏览器预览 2 分钟？仅本机 127.0.0.1:3001，结束后清理。可能唤醒 WSL，中断可能残留资源。请勿登录、上传资料、粘贴敏感信息或忽略证书警告。',
            'egress-lab': '仅限空白 AgentHarbor-Lab。允许传入离线底座和公开模板，临时创建内部网络与容器，模拟代理和 DNS 中断及恢复？不使用真实密钥、不发布端口、不探测公网。结束后清理，中断可能残留资源。可能唤醒 WSL。',
            'firewall': '仅限空白 AgentHarbor-Lab。离线构建临时防火墙，允许它管理自己的容器网络，在客机 127.0.0.1:3001 临时发布并从 Windows 本机接收随机数据？不修改宿主防火墙，不使用真实代理。结束后清理，中断可能残留资源。检查期间可能唤醒 WSL。',
            'container': '仅适用于空白专用引擎。允许在 AgentHarbor-Lab 中离线导入一个 Alpine 镜像并运行只读、禁网的非 root 测试容器？结束后清理测试容器和镜像，不安装桌面。中断可能残留制品，检查期间可能唤醒 WSL。',
            'probe': '在 AgentHarbor-Lab 中运行只读检查？检查前会确认运行状态，若此时关机，调用 WSL 仍可能将它唤醒。',
            'engine': '在 AgentHarbor-Lab 中复查基础条件并只读查询本地 Docker 引擎和 Compose 版本？不会创建容器。若检查期间关机，调用 WSL 仍可能将它唤醒。',
            'recovery': '在 AgentHarbor-Lab 检查专用引擎和两个工作区的目录及身份记录？不读取账号或项目内容，不启动桌面，不改文件。可能唤醒 WSL。',
            'trial': '复查 AgentHarbor-Lab 和本地引擎，将已校验的公开离线包传到客机临时目录（约 1.76 GB）并校验清理？不会安装。若检查期间关机，调用 WSL 仍可能将它唤醒。',
            'loopback': '复查 AgentHarbor-Lab 和本地引擎，在客机 127.0.0.1:3001 临时监听并从 Windows 本机接收一次随机测试数据？不改网络设置。若检查期间关机，调用 WSL 仍可能将它唤醒。',
        }
        if action in prompts:
            if not messagebox.askokcancel('确认操作', prompts[action], default='cancel'):
                return
            arguments.append('--confirm')
        launch(arguments, cache=cache)

    def launch(arguments, settings=None, cache=None):
        wake = arguments[0] in ('create', 'resume') and wake_allowed.get()
        wake_allowed.set(False)
        if wake and not messagebox.askokcancel('允许本次唤醒？',
                '仅在已存在且已停止时启动 AgentHarbor-Lab。可能运行其中的启动服务。请确认它是可信的专用环境。停止桌面不会强制关闭 WSL。', default='cancel'):
            if settings is not None:
                settings.clear()
            return
        stop.clear()
        cache_choice.state(['disabled'])
        wake_choice.state(['disabled'])
        for button in buttons:
            button.state(['disabled'])
        root.protocol('WM_DELETE_WINDOW', lambda: messagebox.showinfo('Agent Harbor', '任务仍在运行，请等待结束。'))
        result.set('正在检查本地文件和空间…' if arguments[0] == 'download' and '--confirm' not in arguments else '正在处理，请勿重复启动。')
        if arguments[0] == 'desktop':
            result.set('正在传输离线包、启动临时桌面并核对 HTTPS。请等待清理完成。' +
                       ('预览约 2 分钟，不保留文件。' if '--preview' in arguments else ''))
        progress.start()
        threading.Thread(target=worker, args=(arguments, settings, cache, wake)).start()
        root.after(200, poll)

    tabs = ttk.Notebook(panel)
    tabs.grid(row=2, sticky='ew')
    workspaces = ttk.Frame(tabs, padding=10)
    advanced = ttk.Frame(tabs, padding=10)
    for page, title in ((workspaces, '工作区'), (advanced, '诊断与临时预览')):
        tabs.add(page, text=title)
        for column in (0, 1):
            page.columnconfigure(column, weight=1, uniform='actions')

    def actions(page, row, items, connected=False):
        for index, (label, action) in enumerate(items):
            button = ttk.Button(page, text=label, command=lambda name=action: start(name, connected))
            button.grid(row=row + index // 2, column=index % 2, sticky='ew', padx=4, pady=4, ipady=4)
            buttons.append(button)

    ttk.Label(workspaces, text='1  首次：准备专用环境和离线包').grid(row=0, columnspan=2, sticky='w', pady=5)
    actions(workspaces, 1, [('没有 WSL？安装指南', 'wsl-guide'), ('准备专用环境', 'prepare-guest'), ('下载或补齐离线包', 'download'),
                            ('校验已有离线包', 'verify')])
    ttk.Label(workspaces, text='2  选择工作区和底座来源').grid(row=3, column=0, sticky='w', pady=5)
    cache_choice = ttk.Combobox(workspaces, state='readonly', values=('每次传输', '传输并缓存（客机约 1.1 GB）', '从缓存重开'))
    cache_choice.current(0)
    cache_choice.grid(row=3, column=1, sticky='ew', padx=4, pady=4)
    wake_allowed = tk.BooleanVar(value=False)
    wake_choice = ttk.Checkbutton(workspaces, text='允许本次唤醒已停止的 AgentHarbor-Lab', variable=wake_allowed)
    wake_choice.grid(row=4, columnspan=2, sticky='w', padx=4, pady=4)
    actions(workspaces, 5, [('新建离线工作区', 'create'), ('重开离线工作区', 'resume')])
    actions(workspaces, 6, [('新建联网工作区', 'create'), ('重开联网工作区', 'resume')], connected=True)
    ttk.Label(workspaces, text='3  桌面就绪后打开，保存文件后停机').grid(row=7, columnspan=2, sticky='w', pady=5)
    viewer_button = ttk.Button(workspaces, text='打开桌面', state='disabled')
    viewer_button.grid(row=8, column=0, sticky='ew', padx=4, pady=4, ipady=4)
    stop_button = ttk.Button(workspaces, text='停机并保留', command=stop_session, state='disabled')
    stop_button.grid(row=8, column=1, sticky='ew', padx=4, pady=4, ipady=4)
    actions(advanced, 0, [('查看实验环境状态', 'status'), ('检查实验环境', 'probe'),
                          ('检查专用引擎', 'engine'), ('恢复检查', 'recovery'), ('演练离线传输', 'trial'),
                          ('测试本机连接', 'loopback'), ('测试离线容器隔离', 'container'),
                          ('测试共享防火墙', 'firewall'), ('演练代理与 DNS 故障', 'egress-lab'),
                          ('检查临时桌面', 'desktop'), ('浏览器预览 2 分钟', 'preview'), ('测试内部 Chrome', 'chrome')])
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
