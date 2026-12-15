ObjC.import('AppKit');

function setupForm(defaults, replacing = false, resuming = false) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = '创建 Agent Harbor 工作空间';
    alert.informativeText = '将创建独立客机（3 CPU、4 GiB 内存），首次初始化可能联网。请使用自己的 Shadowsocks-2022 AES-128-GCM 出口，密钥将存入客机私有配置。';
    if (replacing) {
        alert.messageText = '更换工作空间出口';
        alert.informativeText = '请先保存工作。填写完整的新配置（不是原值）。将重建三个服务，保留资料和时区，客机仅保留上一份配置供恢复。不会自动测试公网。';
    }
    if (resuming) {
        alert.messageText = '继续 Agent Harbor 首次安装';
        alert.informativeText = '已验证原客机，尚未写入代理配置。请填写独立出口参数，密钥将存入客机私有配置。';
    }
    alert.addButtonWithTitle(replacing ? '更换并重启服务' : resuming ? '继续安装' : '创建并打开');
    alert.addButtonWithTitle('取消');
    const rows = [
        ['EGRESS_SERVER_IP', '代理 IPv4', '服务器地址'],
        ['EGRESS_SERVER_PORT', 'TCP 端口', '1–65535，不含 53'],
        ['SS_PASSWORD', '代理密钥', '16 字节密钥的 Base64 编码'],
        ['EXPECTED_EGRESS_IP', '预期出口 IPv4', '可选，用于手动检查出口'],
        ['DNS_UPSTREAM_IP', '隧道内 DNS', 'IPv4 地址'],
        ['DNS_UPSTREAM_PORT', 'DNS TCP 端口', '1–65535'],
        ['SANDBOX_TZ', '桌面时区', '例如 Etc/UTC']
    ];
    if (replacing) rows.pop();
    const view = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, 430, rows.length * 34));
    const fields = {};
    rows.forEach(([key, title, hint], index) => {
        const bottom = (rows.length - index - 1) * 34 + 4;
        const label = $.NSTextField.labelWithString(title);
        label.frame = $.NSMakeRect(0, bottom + 2, 122, 20);
        view.addSubview(label);
        const type = key === 'SS_PASSWORD' ? $.NSSecureTextField : $.NSTextField;
        const field = type.alloc.initWithFrame($.NSMakeRect(124, bottom, 304, 24));
        field.placeholderString = hint;
        field.stringValue = defaults[key] || '';
        field.setAccessibilityLabel(title);
        view.addSubview(field);
        fields[key] = field;
    });
    alert.accessoryView = view;
    alert.window.initialFirstResponder = fields.EGRESS_SERVER_IP;
    return {alert, fields};
}

function readForm(fields) {
    const values = {};
    Object.keys(fields).forEach(key => { values[key] = ObjC.unwrap(fields[key].stringValue); });
    return values;
}

function fieldError(values) {
    for (const key of ['EGRESS_SERVER_IP', 'DNS_UPSTREAM_IP', 'EXPECTED_EGRESS_IP']) {
        if (key === 'EXPECTED_EGRESS_IP' && !values[key]) continue;
        const parts = values[key].split('.');
        if (parts.length !== 4 || !parts.every(part => /^(0|[1-9][0-9]{0,2})$/.test(part) && Number(part) <= 255)) {
            return [key, '请检查 IPv4 地址，使用四段十进制数字。'];
        }
    }
    for (const key of ['EGRESS_SERVER_PORT', 'DNS_UPSTREAM_PORT']) {
        if (!/^[1-9][0-9]{0,4}$/.test(values[key]) || Number(values[key]) > 65535 ||
            (key === 'EGRESS_SERVER_PORT' && values[key] === '53')) return [key, '请检查 TCP 端口，代理端口不能为 53。'];
    }
    if (!/^[A-Za-z0-9+/]{22}==$/.test(values.SS_PASSWORD)) return ['SS_PASSWORD', '密钥须为 16 字节的 Base64 编码。'];
    if ('SANDBOX_TZ' in values && (!/^[a-zA-Z0-9_+/-]+$/.test(values.SANDBOX_TZ) || $.NSTimeZone.timeZoneWithName(values.SANDBOX_TZ).isNil())) {
        return ['SANDBOX_TZ', '请填写有效时区，例如 Etc/UTC。'];
    }
    return null;
}

function run(args) {
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    app.activateIgnoringOtherApps(true);
    const replacing = args[1] === 'replace';
    const prepared = args[1] === 'prepared' || args[1] === 'configure';
    let folder;
    if (!replacing && !prepared) {
        folder = $.NSOpenPanel.openPanel;
        folder.message = '选择已准备的 Agent Harbor ARM64 离线包目录';
        folder.canChooseDirectories = true;
        folder.canChooseFiles = false;
        folder.allowsMultipleSelection = false;
        if (Number(folder.runModal) !== Number($.NSModalResponseOK)) return 'null';
    }
    const form = setupForm(JSON.parse(args[0]), replacing, ['import', 'configure'].includes(args[1]));
    while (Number(form.alert.runModal) === Number($.NSAlertFirstButtonReturn)) {
        const values = readForm(form.fields);
        const error = fieldError(values);
        if (!error) return JSON.stringify(replacing || prepared ? values : {folder: ObjC.unwrap(folder.URL.path), values});
        form.alert.informativeText = error[1];
        form.alert.window.initialFirstResponder = form.fields[error[0]];
    }
    return 'null';
}
