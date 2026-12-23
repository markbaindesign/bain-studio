#!/usr/bin/python3
"""Spread the studio dashboard over the monitors, one window each, or bring it back to one.

    dashboard_screens.py split    a window on every monitor (up to three), left to right
    dashboard_screens.py join     close those and open a single window
    dashboard_screens.py raise P  bring forward the terminal window that process P runs in

Each window is http://localhost:5555/screen/<n>. The page remembers what was open on each.
Chromium names an app window after its address, which is how the windows are found again.
Uses /usr/bin/python3 because the GNOME bindings (gi, Wnck) are system packages.
"""
import os
import subprocess
import sys
import time

URL = os.environ.get('DASHBOARD_URL', 'http://localhost:5555').rstrip('/')
MAX_SCREENS = 3


def plan(monitors):
    """[(x, y, w, h)] in any order -> [(screen number, area)], left to right."""
    return list(enumerate(sorted(monitors, key=lambda m: (m[0], m[1]))[:MAX_SCREENS], start=1))


def window_name(path=''):
    """The WM_CLASS instance Chromium gives an app window at this address."""
    return 'localhost__' + path.strip('/').replace('/', '_') if path else 'localhost'


def is_dashboard(instance, title, name):
    """The title check keeps this off any other app served from localhost."""
    return instance == name and 'Bain Design' in title


def desktop_env():
    """The dashboard service starts before the desktop, so it has no DISPLAY of its own."""
    out = subprocess.run(['systemctl', '--user', 'show-environment'], stdout=subprocess.PIPE, text=True).stdout
    for line in out.splitlines():
        key, _, value = line.partition('=')
        if key in ('DISPLAY', 'XAUTHORITY'):
            os.environ.setdefault(key, value)
    if not os.environ.get('DISPLAY'):
        sys.exit('No desktop session found')


class Desktop:
    def __init__(self):
        import gi
        gi.require_version('Gdk', '3.0')
        gi.require_version('Gtk', '3.0')
        gi.require_version('Wnck', '3.0')
        from gi.repository import Gdk, Gtk, Wnck
        self.Gtk, self.Wnck = Gtk, Wnck
        self.display = Gdk.Display.get_default()
        if self.display is None:
            sys.exit('Could not reach the desktop')
        self.screen = Wnck.Screen.get_default()

    def settle(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            while self.Gtk.events_pending():
                self.Gtk.main_iteration()
            if time.time() >= end:
                return
            time.sleep(0.02)

    def monitors(self):
        areas = [self.display.get_monitor(i).get_geometry() for i in range(self.display.get_n_monitors())]
        return [(a.x, a.y, a.width, a.height) for a in areas]

    def windows(self):
        self.settle()
        self.screen.force_update()
        return self.screen.get_windows()

    def find(self, name):
        return [w for w in self.windows()
                if is_dashboard(w.get_class_instance_name() or '', w.get_name() or '', name)]

    def open(self, path=''):
        # Its own unit, so restarting the dashboard service does not close the window.
        env = [f'--setenv={k}={os.environ[k]}' for k in ('DISPLAY', 'XAUTHORITY') if os.environ.get(k)]
        subprocess.run(['systemd-run', '--user', '--collect', '--quiet', *env,
                        'chromium', f'--app={URL}/{path}'], check=True)
        for _ in range(60):
            self.settle(0.25)
            found = self.find(window_name(path))
            if found:
                return found[0]
        sys.exit(f'The window for {URL}/{path} did not open')

    def place(self, window, area):
        """Maximise on the monitor holding `area`; mutter keeps clear of panels there."""
        x, y, w, h = area
        W = self.Wnck
        window.unmaximize()
        self.settle(0.3)
        window.set_geometry(W.WindowGravity.STATIC,
                            W.WindowMoveResizeMask.X | W.WindowMoveResizeMask.Y
                            | W.WindowMoveResizeMask.WIDTH | W.WindowMoveResizeMask.HEIGHT,
                            x + 60, y + 60, w - 700, h - 200)
        self.settle(0.3)
        window.maximize()
        window.activate(0)
        self.settle(0.2)

    def close(self, windows):
        for w in windows:
            w.close(0)
        self.settle(0.3)


def split(desk):
    screens = plan(desk.monitors())
    if len(screens) < 2:
        sys.exit('Only one monitor is connected')
    single = desk.find(window_name())
    for n, area in screens:
        path = f'screen/{n}'
        found = desk.find(window_name(path))
        desk.place(found[0] if found else desk.open(path), area)
    desk.close(single)


def join(desk):
    if not desk.find(window_name()):
        desk.open()
    for n in range(1, MAX_SCREENS + 1):
        desk.close(desk.find(window_name(f'screen/{n}')))


def ancestors(pid):
    """The process and its parents, nearest first."""
    chain = []
    while pid > 1:
        chain.append(pid)
        try:
            with open(f'/proc/{pid}/stat') as f:
                pid = int(f.read().rsplit(')', 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
    return chain


def raise_window(desk, pid):
    by_pid = {w.get_pid(): w for w in reversed(desk.windows())}
    window = next((by_pid[p] for p in ancestors(pid) if p in by_pid), None)
    if window is None:
        sys.exit('That terminal has no window on this desktop')
    window.activate(0)
    desk.settle(0.2)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'raise' and sys.argv[2].isdigit():
        desktop_env()
        raise_window(Desktop(), int(sys.argv[2]))
        sys.exit()
    actions = {'split': split, 'join': join}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    desktop_env()
    actions[sys.argv[1]](Desktop())
