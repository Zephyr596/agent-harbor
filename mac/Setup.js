ObjC.import('AppKit');

function setupForm(defaults, replacing = false, resuming = false) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = 'Create Agent Harbor workspace';
    alert.informativeText = 'Creates a dedicated guest (3 CPUs, 4 GiB memory); first initialization may use the network. Use your own Shadowsocks-2022 AES-128-GCM egress. The key is stored in the guest\'s private configuration.';
    if (replacing) {
        alert.messageText = 'Change workspace egress';
        alert.informativeText = 'Save your work first. Enter the complete new configuration (not the old values). The three services are rebuilt; data and timezone are kept, and the guest keeps only the previous configuration for restoring. The public network is not tested automatically.';
    }
    if (resuming) {
        alert.messageText = 'Continue Agent Harbor first install';
        alert.informativeText = 'The original guest is verified; no proxy configuration has been written yet. Enter the independent egress settings. The key is stored in the guest\'s private configuration.';
    }
    alert.addButtonWithTitle(replacing ? 'Replace and restart services' : resuming ? 'Continue install' : 'Create and open');
    alert.addButtonWithTitle('Cancel');
    const rows = [
        ['EGRESS_SERVER_IP', 'Proxy IPv4', 'Server address'],
        ['EGRESS_SERVER_PORT', 'TCP port', '1–65535, not 53'],
        ['SS_PASSWORD', 'Proxy key', 'Base64 of a 16-byte key'],
        ['EXPECTED_EGRESS_IP', 'Expected egress IPv4', 'Optional, for checking egress'],
        ['DNS_UPSTREAM_IP', 'Tunneled DNS', 'IPv4 address'],
        ['DNS_UPSTREAM_PORT', 'DNS TCP port', '1–65535'],
        ['SANDBOX_TZ', 'Desktop timezone', 'e.g. Etc/UTC']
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
            return [key, 'Check the IPv4 address: four decimal numbers.'];
        }
    }
    for (const key of ['EGRESS_SERVER_PORT', 'DNS_UPSTREAM_PORT']) {
        if (!/^[1-9][0-9]{0,4}$/.test(values[key]) || Number(values[key]) > 65535 ||
            (key === 'EGRESS_SERVER_PORT' && values[key] === '53')) return [key, 'Check the TCP port. The proxy port cannot be 53.'];
    }
    if (!/^[A-Za-z0-9+/]{22}==$/.test(values.SS_PASSWORD)) return ['SS_PASSWORD', 'The key must be Base64 of 16 bytes.'];
    if ('SANDBOX_TZ' in values && (!/^[a-zA-Z0-9_+/-]+$/.test(values.SANDBOX_TZ) || $.NSTimeZone.timeZoneWithName(values.SANDBOX_TZ).isNil())) {
        return ['SANDBOX_TZ', 'Enter a valid timezone, e.g. Etc/UTC.'];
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
        folder.message = 'Choose the prepared Agent Harbor ARM64 offline bundle folder';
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
