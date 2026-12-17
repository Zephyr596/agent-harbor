ObjC.import('AppKit');

function keyringForm(create) {
    const alert = $.NSAlert.alloc.init;
    alert.messageText = create ? 'Create a keyring password for Claude' : 'Unlock the Claude keyring';
    alert.informativeText = 'Continue only if you just clicked "Open Claude". Use the workspace\'s own password, not your Mac or Claude account password.';
    alert.addButtonWithTitle(create ? 'Create and start' : 'Unlock and start');
    alert.addButtonWithTitle('Cancel');
    const labels = create ? ['New password', 'Repeat new password'] : ['Keyring password'];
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
        form.alert.informativeText = 'Use a non-empty password without line breaks and at most 1024 bytes. When creating, both entries must match.';
    }
    return 'null';
}
