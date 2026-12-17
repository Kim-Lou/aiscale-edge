"""Exercise the field display launcher with fake X11 clients, without a display."""
from pathlib import Path
import subprocess
import tempfile
import unittest

DEPLOY = Path(__file__).resolve().parents[2] / 'deploy/k1mini'


class KioskTest(unittest.TestCase):
    def test_launchers_parse(self):
        for script in (DEPLOY / 'kiosk').glob('*.sh'):
            subprocess.run(['bash', '-n', str(script)], check=True)

    def test_fbdev_does_not_select_hdmi(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / '.local/share/aiscale-edge'
            store.mkdir(parents=True)
            launcher = (DEPLOY / 'start-installed-screen.sh').read_text()
            launcher = launcher.replace('exec /usr/bin/python3', 'echo')
            for tool, command in [('hostname', 'echo scale002'), ('date', 'true'),
                                  ('xrandr', 'echo switch-hdmi'), ('xset', 'echo xset "$@"')]:
                path = root / tool
                path.write_text('#!/bin/sh\n' + command + '\n')
                path.chmod(0o755)
            for fbdev in ('1', '0'):
                with self.subTest(fbdev=fbdev):
                    env = dict(HOME=tmp, PATH=tmp, AISCALE_FBDEV=fbdev)
                    subprocess.run(['/bin/sh', '-c', launcher], env=env, check=True)
                    log = store / 'field-screen.log'
                    result = log.read_text()
                    self.assertEqual('switch-hdmi' in result, fbdev == '0')
                    self.assertIn('xset s off', result)
                    self.assertIn('xset -dpms', result)
                    self.assertIn('field-screen.py', result)
                    log.unlink()

    def test_session_retries_window_manager_and_keeps_server_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, body in [('xauth', 'exit 0'), ('id', 'echo kickpi'),
                               ('xfwm4', 'echo "$XAUTHORITY" >> "$HOME/tries"; exit 1'),
                               ('wmctrl', 'exit 1')]:
                path = root / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)
            session = DEPLOY / 'kiosk/session.sh'
            env = dict(HOME=tmp, PATH=tmp + ':/usr/bin:/bin', XAUTHORITY='/run/test')
            result = subprocess.run(['/bin/bash', str(session)], env=env, timeout=8)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((root / 'tries').read_text().splitlines(), ['/run/test'] * 3)
