ObjC.import('AppKit');

function failureHint(reason) {
    const hints = {
        preflight: '启动准备失败，请刷新本机状态并检查隔离',
        package: '解包或校验失败，请检查离线包与磁盘空间',
        keyring_input: '钥匙串输入或资料检查失败，请保留原资料',
        keyring_start: '请检查钥匙串解锁和应用启动，不要重置资料',
        container: '请检查应用容器与可执行文件',
        process: '应用会话异常结束，原因尚未确认',
        cancelled: '已取消或无法安全输入，请重新发起启动',
        launcher: '启动器无法创建进程，请检查客机资源',
        unknown: '启动未完成，请刷新本机状态'
    };
    return Object.hasOwnProperty.call(hints, reason) ? hints[reason] : hints.unknown;
}

function guidance(report) {
    if (report.tools_result === 'manual') return '未找到 /opt/homebrew/bin/brew。请自行准备可信的 Homebrew 或按本机指南手动安装缺少的工具，再刷新。';
    if (report.tools_result === 'changed') return '工具版本或本机状态已变化，未发起安装。请刷新后重新核对。';
    if (report.tools_result === 'incompatible') return 'Homebrew 提供的 Colima 不是已验证的 0.10.3，未安装。请按本机指南准备兼容版本，不要覆盖日常环境。';
    if (report.tools_result === 'unconfirmed') return '未确认工具准备完成。请核对 Homebrew、已安装版本和网络，确认原任务结束后再刷新。不要覆盖旧版本。';
    if (report.tools_result === 'ready') return '工具检查通过，尚未创建客机。请选择已有离线包或下载，再创建工作空间。';
    if (report.restore_result === 'ready') return '已从备份恢复并通过本地桌面检查。请核对独立出口与资料，再打开应用。未验证账号登录。';
    if (report.restore_result === 'space') return '本机空间不足。新建恢复客机至少需要 16 GiB 加两倍归档大小。';
    if (report.restore_result === 'layout') return '备份的项目或下载目录不符合 ARM64 布局，恢复可能遮挡文件。请保留原件，在独立 Linux 目录演练恢复。';
    if (report.restore_result === 'unconfirmed') return '恢复未确认。请保留原件，刷新并核对客机、同版源码、原备份、用户 UID/GID 和磁盘空间，不要重复创建。';
    if (report.restore_result) return guidance({backup_check: report.restore_result});
    if (report.backup_check) {
        const results = {
            verified: '归档、快照内容和当前版本匹配。未解包或恢复，不代表账号可用。',
            file: '请选择原名、仅本人可读写的私有备份文件，不要选择链接或源码目录内的文件。',
            damaged: '文件与原名中的摘要不符。请保留原件，核对传输是否完整，不要改名绕过校验。',
            source: '当前源码未通过校验，请使用可信的原版源码。',
            changed: '检查期间文件发生变化。请先确认复制或导出已结束。',
            version_mismatch: '快照与当前源码版本不匹配。请使用导出时保留的同版源码。',
            unconfirmed: '无法确认备份完整性。请保留原件，不要解包或覆盖工作空间。'
        };
        return Object.hasOwnProperty.call(results, report.backup_check) ? results[report.backup_check] : results.unconfirmed;
    }
    if (report.open_failure) {
        const hints = {
            cancelled: '已取消，未创建客机。',
            configuration: '配置未通过检查，未创建客机。请在本机重新核对代理、DNS 和时区。',
            identity: '无法核对客机身份或配置。保留原状态目录，不要接管或重建。',
            certificate: '本机入口证书与客机不一致。请勿登录或忽略警告，先核对端口占用和客机身份。',
            firewall: '防火墙未就绪或出口规则不符，已停止后续启动。请勿登录或单独重建防火墙。',
            policy: '工作空间版本或隔离配置不匹配。请保留原环境，核对同版启动器与备份。',
            services: '底座启动未完成。请刷新并核对整组服务，不要单独启动容器。',
            desktop: '桌面未通过本机检查，未开放入口。请刷新并核对服务状态。',
            connection: '未能连接桌面面板。请检查已有启动器和本机端口占用。',
            busy: '其他操作正在进行。请等待操作结束后刷新。',
            timeout: '等待超时，任务可能仍在进行。请先刷新核对状态，不要重复创建或启动。',
            unconfirmed: '无法确认操作结果。请先刷新核对状态，不要重复创建或删除资料。'
        };
        return Object.hasOwnProperty.call(hints, report.open_failure) ? hints[report.open_failure] : hints.unconfirmed;
    }
    if (report.backup === 'verified') return '私有备份已校验并导出。桌面服务已停止，客机仍运行。可以重新打开桌面或停止工作空间。';
    if (report.backup === 'unconfirmed') return '未确认导出。请检查版本、目录权限和两端剩余空间。服务可能已停止，请先刷新状态。';
    if (report.installation === 'version_mismatch') return '首次安装使用的版本不同。请换回原版启动器，不要覆盖资料。';
    if (report.resume_failed) return '未能确认安装完成。请检查客机身份、版本、离线包和剩余空间，不要盲目重试。';
    if (report.installation === 'installing') return '首次安装进行中，请等待。';
    if (report.installation === 'restore_pending' && !report.bundle) return '恢复未完成。确认原任务结束后，选择「继续恢复备份」并重新选择原备份和 ARM64 离线包。';
    if (report.installation === 'interrupted') return '首次安装未完成。确认原操作结束后选择「继续首次安装」。会先核验身份和导入进度。';
    const bundle = {verified: '离线包已核验。创建工作空间或从备份恢复时将使用这个目录。',
        directory: '请选取项目外的独立目录，确认可访问且不是链接。',
        architecture: '目录里已有其他架构的文件，请为 ARM64 选择单独的目录。',
        download_failed: '下载未完成。检查网络、空间和目录内容，确认没有其他下载后再选同一目录续传。',
        resume_refused: '服务器拒绝续传，已丢弃该文件的残片。请重新选择同一目录下载，完整文件会复用。',
        base: '基础镜像或防火墙文件缺失、损坏或架构不符。请使用独立的 ARM64 目录。',
        chrome: 'Chrome 安装包缺失或损坏。可选择「下载或补齐离线包」。',
        claude: 'Claude 安装包缺失或损坏。请补齐完整桌面包。',
        keyring: '钥匙串依赖缺失或损坏。请补齐完整桌面包。'};
    if (report.bundle && report.bundle !== 'verified') return bundle[report.bundle];
    if (report.blockers && report.blockers.length) {
        const missing = {colima_missing: 'Colima 0.10.3', docker_missing: 'Docker CLI', ssh_missing: '系统 SSH',
            colima_incompatible: 'Colima 版本不匹配（仅验证过 0.10.3）', colima_unconfirmed: '无法读取 Colima 版本',
            python3_missing: 'Python 3.10+', osascript_missing: 'osascript', regular_user_required: '普通用户',
            creation_disk_below_16_gib: '至少 16 GiB 可用磁盘'};
        return '请检查本机依赖：' + report.blockers.map(key => missing[key]).join('、') + '。完成后刷新本机状态。';
    }
    if (report.bundle === 'verified') return bundle.verified;
    if (report.egress_change === 'pending') return '出口切换未完成。请先确认原操作已结束，再恢复上次出口。不要重复安装。';
    if (report.egress_result === 'unconfirmed') return '未确认操作完成。请核对状态和客机版本，不要盲目重试。';
    if (report.egress_result === 'restored') return '已恢复上一份配置。登录前请重新检查独立出口。';
    if (report.egress_result === 'replaced') return '已更换配置。请检查独立出口，失败时可恢复上次出口。';
    if (report.disconnect_refused) return '应用仍在运行。请保存工作并正常退出应用，再断开连接。';
    if (report.reopen_failed) return '无法确认桌面连接或打开浏览器。请勿登录，检查连接后刷新。';
    if (report.busy && report.vm !== 'running') return '启动器正在操作，请稍后刷新。';
    if (report.vm === 'absent') return '没有离线包？请选择「下载或补齐离线包」。已有 ARM64 离线包时可先校验，或直接创建。';
    if (report.vm === 'stopped') return '工作空间已关机。打开桌面会启动专用客机。';
    if (report.services === 'unverified') return '无法核验工作空间。检查安装进度、依赖和 status，不要删除资料。';
    if (report.services === 'stopped') return '桌面服务已停止。可重新打开桌面，或选择「停止工作空间」关闭客机。';
    if (report.services === 'incomplete') return '服务未全部运行。请检查启动进度或重新打开桌面。';
    if (report.desktop !== 'ready') return '桌面未通过本机检查。请勿登录，稍后刷新或查看故障指南。';
    if (report.egress === 'failed') {
        if (report.egress_detail === 'local') return '本机隔离检查失败，已跳过公网测试。请勿登录，先刷新并检查桌面状态。';
        if (report.egress_detail === 'direct') return '未确认防火墙阻止直连。请勿登录，核对客机版本和防火墙，不要改用直连。';
        if (report.egress_detail === 'proxy') return '代理未返回有效公网 IPv4。请勿登录，核对代理配置、隧道 DNS 和检测服务可用性。';
        if (report.egress_detail === 'mismatch') return '实际出口与预期 IPv4 不一致。请勿登录，先向代理提供方核实出口地址。';
        return '出口未通过或检查中断。请勿登录，核对代理、DNS 和隔离状态。';
    }
    if (report.egress === 'unchecked') return '登录前请检查出口。应用就绪不代表联网或已登录。';
    if (report.chrome === 'awaiting_consent') return '请在工作空间的 Chrome 中自行查看首次启动条款。';
    if (report.chrome === 'unverified' || report.claude === 'unverified') return '应用检查未通过，请查看桌面窗口并刷新。';
    return '在浏览器桌面打开应用并自行确认登录。网络变化后需重新检查出口。';
}

function dashboard(report, options) {
    const alert = $.NSAlert.alloc.init;
    const connected = options.includes('disconnect');
    alert.messageText = connected ? 'Agent Harbor · 桌面连接中' : 'Agent Harbor · 本机工作空间';
    const labels = {absent: '未启动', stopped: '已停止', running: '运行中', ready: '就绪',
        unchecked: '未检查', unverified: '未核验', incomplete: '未全部运行', failed: '未通过',
        passed: '本次通过', awaiting_consent: '等待查看条款'};
    const names = {open: report.vm === 'absent' ? '创建工作空间' : '打开浏览器桌面',
        'restore-backup': report.installation === 'restore_pending' ? '继续恢复备份' : '从备份创建工作空间',
        'open-links': '打开桌面并允许本次链接实验',
        resume: '继续首次安装', backup: '停止桌面并导出私有备份', 'check-backup': '离线校验私有备份',
        'prepare-tools': '用 Homebrew 准备缺少的工具',
        'verify-bundle': '校验已有离线包', 'download-bundle': '下载或补齐离线包',
        reopen: '重新打开浏览器桌面', viewer: '用独立 Chrome 窗口打开桌面', refresh: '刷新本机状态', copy: '复制脱敏诊断',
        'change-egress': '更换独立出口', 'restore-egress': '恢复上次出口',
        resources: '查看资源占用', 'check-egress': '检查独立出口', stop: '停止工作空间'};
    const rows = report.vm === 'absent' ? ['首次使用 · Apple Silicon', '准备离线包 → 填写独立代理 → 打开桌面'] :
        ['专用客机：' + labels[report.vm],
        '底层服务：' + labels[report.services], '本机桌面：' + labels[report.desktop],
        '独立出口：' + labels[report.egress], 'Chrome：' + labels[report.chrome],
        'Claude：' + labels[report.claude], '账号登录：仅由你确认'];
    if (report.egress === 'passed') {
        rows.push(report.egress_detail === 'matched' ? '预期出口 IPv4：匹配' : '未指定预期出口 IPv4，未核对地址');
    }
    for (const name of ['chrome', 'claude']) {
        if (report.last_failures && report.last_failures[name]) {
            rows.push((name === 'chrome' ? 'Chrome' : 'Claude') + ' 上次启动：' + failureHint(report.last_failures[name]));
        }
    }
    const usage = report.resources;
    if (usage === 'failed') {
        rows.push('未取得完整样本。请刷新状态，等应用稳定后再采样。');
    } else if (usage) {
        rows.push('', '本次采样 · 3 次中位数（CPU 100% 为一核）');
        const titles = {workspace: '容器合计', chrome: '其中 Chrome', claude: '其中 Claude'};
        for (const name of ['workspace', 'chrome', 'claude']) {
            if (usage[name]) rows.push(titles[name] + '：' + usage[name].mib + ' MiB · CPU ' + usage[name].cpu + '%');
        }
        rows.push('容器内存峰值：' + usage.workspace.peak_mib + ' MiB',
            'Linux 客机已用：' + usage.host.mib + ' MiB（含容器）');
    }
    if (report.bundle === 'verified') rows.push('ARM64 完整桌面包：已校验');
    if (connected) rows.push('保持此窗口开启。断开连接后可选择停机。');
    else if (report.busy) rows.push('启动器占用中，停机前请先退出应用和启动器。');
    alert.informativeText = rows.join('\n') + '\n\n' + guidance(report);
    const menu = $.NSPopUpButton.alloc.initWithFramePullsDown($.NSMakeRect(0, 0, 340, 30), false);
    options.filter(action => action !== 'disconnect').forEach(action => menu.addItemWithTitle(names[action]));
    alert.accessoryView = menu;
    alert.addButtonWithTitle('执行');
    alert.addButtonWithTitle(connected ? '断开连接' : '关闭');
    return {alert, menu};
}

function progress(action) {
    const alert = $.NSAlert.alloc.init;
    const labels = {create: '正在准备客机和导入离线包', open: '正在启动并核验桌面',
        'query-tools': '正在查询 Homebrew 提供的版本', 'install-tools': '正在复核并安装缺少的工具',
        'restore-backup': '正在核验客机、恢复资料并启动桌面',
        'check-backup': '正在核对私有备份与源码版本，不解包',
        resume: '正在核验客机并继续首次安装', backup: '正在停止桌面、校验并导出私有备份',
        'verify-bundle': '正在离线校验 ARM64 桌面包', 'download-bundle': '正在下载并校验 ARM64 桌面包',
        'change-egress': '正在更换出口并检查本机隔离', 'restore-egress': '正在恢复上次出口',
        resources: '正在采样工作空间的 CPU 和内存', stop: '正在停止工作空间', 'check-egress': '正在检查独立出口'};
    alert.messageText = labels[action];
    alert.informativeText = '可能需要几分钟。隐藏提示不会中断操作，请勿重复启动。';
    const indicator = $.NSProgressIndicator.alloc.initWithFrame($.NSMakeRect(0, 0, 320, 18));
    indicator.indeterminate = true;
    indicator.startAnimation(null);
    alert.accessoryView = indicator;
    alert.addButtonWithTitle('隐藏提示');
    return alert;
}

function selectBundle(download) {
    const folder = $.NSOpenPanel.openPanel;
    folder.canChooseDirectories = true;
    folder.canChooseFiles = false;
    folder.canCreateDirectories = download;
    folder.allowsMultipleSelection = false;
    folder.prompt = download ? '检查下载量' : '离线校验';
    folder.message = download ? '请选择空目录或之前使用的 ARM64 下载目录。先检查本地文件和剩余空间，确认后才下载。' :
        '请选择 ARM64 完整离线包目录。仅校验，不联网、不创建客机。';
    return folder;
}

function toolsPlan(stage, summary) {
    const alert = $.NSAlert.alloc.init;
    const install = stage === 'install';
    alert.messageText = install ? '允许 Homebrew 安装工具？' : '允许 Homebrew 查询版本？';
    alert.informativeText = summary + (install ? '\n将通过 Mac 网络下载并安装以上命令行工具及其依赖，可能更改共享依赖和命令链接。版本以 Homebrew 实际安装结果为准。不会创建客机。' :
        '\n使用本机 /opt/homebrew/bin/brew 查询软件信息，可能联网和写入缓存。只在信任该 Homebrew 环境时继续。安装前将再次确认。');
    alert.addButtonWithTitle('取消');
    alert.addButtonWithTitle(install ? '同意并安装' : '同意查询');
    return alert;
}

function downloadPlan(summary, ready) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = ready ? '准备 ARM64 离线包？' : '下载目录空间不足';
    alert.informativeText = summary + (ready ? '\n确认后可通过 Mac 网络补齐公开文件，不创建客机。' : '');
    alert.addButtonWithTitle(ready ? '取消' : '返回');
    if (ready) alert.addButtonWithTitle('同意并下载');
    return alert;
}

function confirmRestore(retry) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = retry ? '继续在原客机中恢复？' : '从备份创建独立工作空间？';
    alert.informativeText = (retry ? '只继续同一份备份的中断任务。' : '新建 3 CPU、4 GiB 内存的专用客机。初始化系统可能联网。') +
        '仅使用本人可信的备份。将私有资料传入本地客机，沿用备份中的出口配置并启动桌面。请确认旧工作空间已停止。不会自动打开浏览器或登录账号。';
    alert.addButtonWithTitle('取消');
    alert.addButtonWithTitle('恢复并启动桌面');
    return alert;
}

function backupFile(restore) {
    const chooser = $.NSOpenPanel.openPanel;
    chooser.canChooseDirectories = false;
    chooser.canChooseFiles = true;
    chooser.allowsMultipleSelection = false;
    chooser.resolvesAliases = false;
    chooser.prompt = restore ? '选择备份' : '离线校验';
    chooser.message = restore ? '请选择本人妥善保管的原名 .tar 备份。还需要同版源码与 ARM64 离线包。核对后会另行确认恢复。' :
        '仅选择本人导出且妥善保管的原名 .tar 备份。只在本机读取并核对，不解包、不恢复、不上传。';
    return chooser;
}

function backupFolder() {
    const folder = $.NSOpenPanel.openPanel;
    folder.canChooseDirectories = true;
    folder.canChooseFiles = false;
    folder.canCreateDirectories = true;
    folder.allowsMultipleSelection = false;
    folder.prompt = '停止桌面并导出';
    folder.message = '请先保存工作并退出应用。备份未加密，包含代理密钥、浏览器、账号和钥匙串资料。仅选择本机私有目录，不要使用网盘或共享文件夹。导出后不会自动重启桌面。';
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
        confirm.messageText = action === 'disconnect' ? '断开浏览器桌面连接？' :
            action === 'stop' ? '停止专用客机并保留资料？' : '允许本次公网检查？';
        confirm.informativeText = action === 'disconnect' ? '应用仍在运行时不会断开。断开后客机继续运行。' :
            action === 'stop' ? '请先保存工作并退出应用。' :
            '先核验隔离，再通过代理访问 api.ipify.org，并测试直连 1.1.1.1:443 是否被阻止。';
        if (action === 'open-links') {
            confirm.messageText = '允许本次桌面连接使用实验性链接转发？';
            confirm.informativeText = '仅用合成数据，不要登录真实账号。桌面面板可手动连接内部 Chrome 与 Claude，转发限定的 claude.ai 链接和实验回调。不会自动启动转发，不使用 Mac 浏览器接收链接。';
        }
        if (action === 'restore-egress') {
            confirm.messageText = '恢复上次出口并重启服务？';
            confirm.informativeText = '请先保存工作。恢复后当前出口配置不会保留。不会自动测试公网。';
        }
        if (action === 'resume') {
            confirm.messageText = '继续原客机的首次安装？';
            confirm.informativeText = '请确认原操作已结束。将按需启动原客机，复用已有配置和导入目录，不会新建或删除客机。';
        }
        confirm.addButtonWithTitle('取消');
        confirm.addButtonWithTitle('继续');
        if (Number(confirm.runModal) === Number($.NSAlertSecondButtonReturn)) return action;
    }
}
