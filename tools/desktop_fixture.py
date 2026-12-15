"""Single-use GTK input and file round-trip fixture for an empty test desktop."""
import ctypes
import os
from pathlib import Path
import re
import select
import sys
import time


def run(identifier, interactive=False):
    if not re.fullmatch('[a-f0-9]{16}', identifier) or os.getuid() == 0:
        raise ValueError('Invalid fixture')
    sys.path.insert(0, '/opt/agent-harbor/notifications')
    from controls import desktop_env
    os.environ.update(desktop_env())
    gtk = ctypes.CDLL('libgtk-3.so.0')
    gtk.gtk_init(None, None)
    gtk.gtk_window_new.restype = gtk.gtk_entry_new.restype = ctypes.c_void_p
    gtk.gtk_entry_get_text.restype = ctypes.c_char_p
    window = ctypes.c_void_p(gtk.gtk_window_new(0))
    entry = ctypes.c_void_p(gtk.gtk_entry_new())
    clicked = False

    @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    def button_press(widget, event, data):
        nonlocal clicked
        clicked = True
        return 0

    if interactive:
        gtk.g_signal_connect_data(entry, b'button-press-event', button_press, None, None, 0)
    gtk.gtk_window_set_title(window, b'Harbor input trial')
    gtk.gtk_container_add(window, entry)
    gtk.gtk_widget_show_all(window)
    gtk.gtk_window_present(window)
    gtk.gtk_widget_grab_focus(entry)
    root = Path('/config/projects')
    upload = root / f'样本 {identifier}.bin'
    result = root / 'Downloads' / f'结果 {identifier}.bin'
    expected = 'harbor他中文输入剪贴板试验-ABC'
    payload = bytes(range(256)) * 4097
    deadline = time.monotonic() + 180
    ready = False
    task = None
    waiting = False
    while time.monotonic() < deadline:
        while gtk.gtk_events_pending():
            gtk.gtk_main_iteration()
        if not ready and gtk.gtk_window_is_active(window):
            print('ready', flush=True)
            ready = True
        if select.select([sys.stdin], [], [], 0.04)[0]:
            request = sys.stdin.readline()
            if not request:
                return
            if waiting and request == 'disconnected\n':
                waiting = False
                task = time.monotonic() + 1
                continue
            if (request != 'start\n' or not ready or task or waiting or (interactive and not clicked)
                    or gtk.gtk_entry_get_text(entry) != expected.encode()):
                raise ValueError('Unexpected input')
            if upload.is_symlink() or upload.stat().st_size != len(payload) or upload.read_bytes() != payload:
                raise ValueError('Unexpected upload')
            waiting = interactive
            task = None if interactive else time.monotonic() + 4
            print('started', flush=True)
        if task and time.monotonic() >= task:
            with result.open('xb') as output:
                output.write(expected.encode() + payload)
            print('processed', flush=True)
            return
    raise TimeoutError('Fixture expired')


if __name__ == '__main__':
    run(sys.argv[1], sys.argv[2:] == ['--interactive'])
