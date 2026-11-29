#!/usr/bin/env python3
"""Exercise fit-all-columns in an isolated GNOME Shell, never the desktop session.

Requires GNOME Shell with --headless, GJS, GTK 4, Python GObject bindings,
D-Bus tools and GLib tools. Run from any directory. Xwayland is also required
for the mixed-client check. Optional: --report /path/to/report.json.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import tempfile
import time

from gi.repository import Gio, GLib

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--report', type=Path)
args = parser.parse_args()
repo = Path(__file__).resolve().parent.parent
reports = []


def wait_for(callback, timeout=10):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            result = callback()
            if result:
                return result
        except (GLib.Error, FileNotFoundError, RuntimeError) as error:
            last_error = error
        time.sleep(0.1)
    raise AssertionError(f'Timed out waiting for condition: {last_error}')


with tempfile.TemporaryDirectory(prefix='paperwm-fit-') as temp:
    root = Path(temp)
    for name in ['data/gnome-shell/extensions', 'config', 'cache', 'runtime']:
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / 'runtime').chmod(0o700)
    extensions = root / 'data/gnome-shell/extensions'
    # Copy instead of installing or modifying the extension on the desktop.
    target = extensions / 'paperwm@paperwm.github.com'
    shutil.copytree(repo, target, ignore=shutil.ignore_patterns('.git', 'tests'))
    subprocess.run(['glib-compile-schemas', str(target / 'schemas')], check=True)
    control = extensions / 'fit-test-control@local'
    control.mkdir()
    control.joinpath('metadata.json').write_text(json.dumps({
        'uuid': control.name, 'name': 'Isolated fit test control',
        'description': 'Temporary test session only',
        'shell-version': [str(version) for version in range(45, 52)],
    }))
    control.joinpath('extension.js').write_text('''
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
export default class TestControl extends Extension {
    enable() { global.context.unsafe_mode = true; }
    disable() { global.context.unsafe_mode = false; }
}
''')
    env = os.environ.copy()
    env.update({
        'XDG_DATA_HOME': str(root / 'data'),
        'XDG_CONFIG_HOME': str(root / 'config'),
        'XDG_CACHE_HOME': str(root / 'cache'),
        'XDG_RUNTIME_DIR': str(root / 'runtime'),
        'GNOME_SHELL_SESSION_MODE': 'user',
        'LIBGL_ALWAYS_SOFTWARE': '1',
        'GTK_A11Y': 'none',
    })
    for key in ['DBUS_SESSION_BUS_ADDRESS', 'WAYLAND_DISPLAY', 'DISPLAY',
                'GSETTINGS_BACKEND', 'GNOME_SHELL_EXTENSIONS_PATH']:
        env.pop(key, None)
    # The launcher writes its own session bus address, not the desktop's.
    launcher = root / 'session.sh'
    launcher.write_text('''#!/bin/bash
set -eu
printf '%s' "$DBUS_SESSION_BUS_ADDRESS" > "$XDG_CONFIG_HOME/test-bus"
gsettings set org.gnome.shell enabled-extensions "['paperwm@paperwm.github.com', 'fit-test-control@local']"
gsettings set org.gnome.shell disable-user-extensions false
gsettings set org.gnome.desktop.interface enable-animations false
exec gnome-shell --headless --wayland --virtual-monitor 1600x900 --wayland-display fit-test
''')
    clients = []
    log = root / 'shell.log'
    shell_log = log.open('w')
    shell = subprocess.Popen(['dbus-run-session', '--', 'bash', str(launcher)],
                             env=env, stdout=shell_log, stderr=subprocess.STDOUT,
                             start_new_session=True)
    try:
        bus_file = root / 'config/test-bus'
        address = wait_for(lambda: bus_file.read_text())
        connection = Gio.DBusConnection.new_for_address_sync(
            address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
            Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)

        def evaluate(code):
            success, value = connection.call_sync(
                'org.gnome.Shell', '/org/gnome/Shell', 'org.gnome.Shell', 'Eval',
                GLib.Variant('(s)', (code,)), GLib.VariantType.new('(bs)'),
                Gio.DBusCallFlags.NONE, 10000, None).unpack()
            if not success:
                raise RuntimeError(value)
            return json.loads(value) if value else None

        wait_for(lambda: evaluate('global.context.unsafe_mode'), timeout=25)
        evaluate(f"import({json.dumps(target.joinpath('tiling.js').as_uri())})"
                 '.then(m => global.fitTestTiling = m); true')
        wait_for(lambda: evaluate('!!global.fitTestTiling?.spaces'))
        evaluate('Main.overview.hide(); true')
        client = root / 'clients.js'
        client.write_text('''
import Gtk from 'gi://Gtk?version=4.0';
import Gio from 'gi://Gio';
const app = new Gtk.Application({application_id: 'local.paperwm.FitTest',
    flags: Gio.ApplicationFlags.NON_UNIQUE});
app.connect('activate', () => {
    for (let i = 0; i < Number(ARGV[0]); i++) {
        const w = new Gtk.ApplicationWindow({application: app,
            title: `${ARGV[1]} ${i}`, default_width: 1000, default_height: 600});
        w.set_child(new Gtk.Label({label: w.title, width_request: Number(ARGV[2]), height_request: 100}));
        w.present();
    }
});
app.run([]);
''')

        def launch(backend, count, title, minimum_width=100):
            client_env = env | {
                'DBUS_SESSION_BUS_ADDRESS': address, 'GDK_BACKEND': backend,
                'WAYLAND_DISPLAY': 'fit-test',
            }
            if backend == 'x11':
                client_env['DISPLAY'] = evaluate("imports.gi.GLib.getenv('DISPLAY')")
                authority = evaluate("imports.gi.GLib.getenv('XAUTHORITY')")
                if authority:
                    client_env['XAUTHORITY'] = authority
            process = subprocess.Popen(['gjs', '-m', str(client), str(count), title,
                                        str(minimum_width)],
                                       env=client_env, stdout=shell_log,
                                       stderr=subprocess.STDOUT)
            clients.append(process)

        def snapshot():
            return evaluate('''(() => {
                const s = global.fitTestTiling.spaces.activeSpace;
                return {mode: s.focusMode, viewport: s.targetX,
                    fitting: !!s._fitAllColumns, selected: s.selectedWindow?.title,
                    work: s.workArea(), columns: Array.from(s, c => c.map(w => ({
                        title: w.title, width: w.get_frame_rect().width,
                        height: w.get_frame_rect().height, x: w.get_frame_rect().x,
                        visibleX: w.clone.targetX + s.targetX,
                        pending: w._fitWidth !== undefined, client: w.get_client_type(),
                    })))};
            })()''')

        def fit(name):
            before = snapshot()
            evaluate('global.fitTestTiling.fitAllColumns(null, '
                     'global.fitTestTiling.spaces.activeSpace); true')
            wait_for(lambda: not snapshot()['fitting'])
            # Observe stability through further compositor frames and resize callbacks.
            time.sleep(0.3)
            after = snapshot()
            assert after['columns'], after
            assert before['selected'] == after['selected'], after
            assert [[w['title'] for w in c] for c in before['columns']] == [
                [w['title'] for w in c] for c in after['columns']], after
            widths = [c[0]['width'] for c in after['columns']]
            assert max(widths) - min(widths) <= 1, after
            for column in after['columns']:
                for w in column:
                    assert w['width'] == column[0]['width'], after
                    assert not w['pending'], after
                    assert w['visibleX'] >= after['work']['x'], after
                    assert w['visibleX'] + w['width'] <= (
                        after['work']['x'] + after['work']['width']), after
            reports.append({'scenario': name, 'state': after})
            print(f'PASS {name}', flush=True)
            return after

        launch('wayland', 3, 'Fit Wayland')
        wait_for(lambda: len(snapshot()['columns']) == 3)
        for mode in ['DEFAULT', 'CENTER', 'EDGE']:
            evaluate(f'global.fitTestTiling.setFocusMode('
                     f'global.fitTestTiling.FocusModes.{mode}, '
                     'global.fitTestTiling.spaces.activeSpace); true')
            evaluate('''global.fitTestTiling.spaces.activeSpace.getWindows().forEach(w => {
                const f = w.get_frame_rect();
                w.move_resize_frame(true, f.x, f.y, 1000, f.height);
            }); true''')
            wait_for(lambda: all(w['width'] == 1000
                                for c in snapshot()['columns'] for w in c))
            fit(f'Wayland resize in {mode.lower()} focus mode')
            fit(f'repeated fit in {mode.lower()} focus mode')

        evaluate('global.fitTestTiling.setFocusMode(0, '
                 'global.fitTestTiling.spaces.activeSpace); true')
        launch('x11', 1, 'Fit X11')
        wait_for(lambda: len(snapshot()['columns']) == 4)
        state = fit('mixed Wayland and X11 clients')
        assert len({w['client'] for c in state['columns'] for w in c}) == 2, state
        evaluate('global.fitTestTiling.slurp('
                 'global.fitTestTiling.spaces.activeSpace[0][0]); true')
        wait_for(lambda: len(snapshot()['columns']) == 3)
        state = fit('vertical stack with mixed clients')
        assert any(len(c) == 2 for c in state['columns']), state

        # A later application resize must not be forced back to the fit width.
        title = state['selected']
        evaluate('''(() => { const w = global.fitTestTiling.spaces.activeSpace.selectedWindow;
            const f = w.get_frame_rect();
            w.move_resize_frame(true, f.x, f.y, 700, f.height); return true; })()''')
        wait_for(lambda: any(w['title'] == title and w['width'] == 700
                            for c in snapshot()['columns'] for w in c))
        fit('fit after a later application resize')

        evaluate('''(() => { const t = global.fitTestTiling; const s = t.spaces.activeSpace;
            s.getWindows().forEach(w => {
                const f = w.get_frame_rect();
                w.move_resize_frame(true, f.x, f.y, 1000, f.height);
            }); return true; })()''')
        wait_for(lambda: all(w['width'] == 1000
                            for c in snapshot()['columns'] for w in c))
        evaluate('''(() => { const t = global.fitTestTiling; const s = t.spaces.activeSpace;
            t.fitAllColumns(null, s);
            s.selectedWindow.delete(global.get_current_time()); return true; })()''')
        wait_for(lambda: sum(map(len, snapshot()['columns'])) == 3)
        wait_for(lambda: not snapshot()['fitting'])
        fit('window closed during fit')
        # A client whose minimum size equals its current size may not emit a
        # resize signal at all. The timeout must release both viewport and widths.
        count = len(snapshot()['columns'])
        launch('wayland', 1, 'Fit constrained', minimum_width=1000)
        wait_for(lambda: len(snapshot()['columns']) == count + 1)
        evaluate('global.fitTestTiling.fitAllColumns(null, '
                 'global.fitTestTiling.spaces.activeSpace); true')
        wait_for(lambda: not snapshot()['fitting'])
        state = snapshot()
        assert all(not w['pending'] for c in state['columns'] for w in c), state
        constrained = [w for c in state['columns'] for w in c
                       if w['title'].startswith('Fit constrained')]
        assert len(constrained) == 1 and constrained[0]['width'] >= 1000, state
        reports.append({'scenario': 'application minimum size and ignored resize', 'state': state})
        print('PASS application minimum size and ignored resize', flush=True)
        evaluate("global.fitTestTiling.spaces.activeSpace.getWindows().find("
                 "w => w.title.startsWith('Fit constrained')).delete(global.get_current_time()); true")
        wait_for(lambda: len(snapshot()['columns']) == count)
        fit('fit after constrained window closes')

        result = {'gnome': subprocess.check_output(['gnome-shell', '--version'], text=True).strip(),
                  'scenarios': reports}
        if args.report:
            args.report.write_text(json.dumps(result, indent=2) + '\n')
        print(f'{len(reports)} compositor scenarios passed', flush=True)
    except Exception:
        shell_log.flush()
        print('\n'.join(log.read_text().splitlines()[-35:]), flush=True)
        raise
    finally:
        for process in clients:
            if process.poll() is None:
                process.terminate()
        if shell.poll() is None:
            os.killpg(shell.pid, signal.SIGTERM)
        try:
            shell.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(shell.pid, signal.SIGKILL)
            shell.wait()
        for process in clients:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        shell_log.close()
