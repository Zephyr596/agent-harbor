ObjC.import('AppKit');

function keyringForm(create) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = create ? '为 Claude 创建钥匙串密码' : '解锁 Claude 钥匙串';
    alert.informativeText = '仅在你刚刚点击「打开 Claude」时继续。使用工作空间的独立密码，不是 Mac 或 Claude 账号密码。';
    alert.addButtonWithTitle(create ? '创建并启动' : '解锁并启动');
    alert.addButtonWithTitle('取消');
    const labels = create ? ['新密码', '再次输入新密码'] : ['钥匙串密码'];
    const view = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, 340, labels.length * 36));
    const fields = labels.map((label, index) => {
        const field = $.NSSecureTextField.alloc.initWithFrame($.NSMakeRect(0, (labels.length - index - 1) * 36 + 5, 340, 26));
        field.placeholderString = label;
        field.setAccessibilityLabel(label);
        view.addSubview(field);
        return field;
    });
    alert.accessoryView = view;
    alert.window.initialFirstResponder = fields[0];
    return {alert, fields};
}

function validatedAnswer(fields) {
    const password = ObjC.unwrap(fields[0].stringValue);
    if (!password.trim() || /[\0\r\n]/.test(password) || $(password).lengthOfBytesUsingEncoding($.NSUTF8StringEncoding) > 1024) return null;
    if (fields.length === 2 && password !== ObjC.unwrap(fields[1].stringValue)) return null;
    return password;
}

function run(args) {
    if (args.length !== 1 || !['create', 'unlock'].includes(args[0])) throw Error('Invalid request');
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    app.activateIgnoringOtherApps(true);
    const form = keyringForm(args[0] === 'create');
    while (form.alert.runModal === $.NSAlertFirstButtonReturn) {
        const password = validatedAnswer(form.fields);
        if (password !== null) return JSON.stringify(password);
        form.alert.informativeText = '请使用非空、无换行且不超过 1024 字节的密码。创建时两次输入必须一致。';
    }
    return 'null';
}
