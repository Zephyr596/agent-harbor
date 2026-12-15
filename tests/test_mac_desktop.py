from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import check_mac_desktop as desktop


class DesktopTrial(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='harbor-desktop.')
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name).resolve() / 'state'
        self.state.mkdir(mode=0o700)
        (self.state / 'profile').write_text('harbor-abcdef012345')
        self.status = dict(busy=True, desktop='ready', chrome='absent', claude='absent')

    def test_only_explicit_temporary_workspace(self):
        alias = self.state.parent / 'alias'
        alias.symlink_to(self.state)
        with patch.object(desktop.mac, 'execute') as diagnose:
            for path, port in ((Path('/Users/test/.agent-harbor-mac'), 33093), (Path('state'), 33093),
                               (alias, 33093), (self.state, 443), (self.state, 65536)):
                with self.assertRaises(ValueError):
                    desktop.check(path, port)
            diagnose.assert_not_called()

    def test_refuse_unready_or_occupied_desktop(self):
        with patch.object(desktop.mac, 'Workspace') as workspace:
            for change in ({'busy': False}, {'desktop': 'failed'}, {'chrome': 'awaiting_consent'},
                           {'claude': 'ready'}, {'chrome': 'unverified'}):
                with patch.object(desktop.mac, 'execute', return_value=self.status | change), self.assertRaises(ValueError):
                    desktop.check(self.state, 33093)
            workspace.assert_not_called()

    def test_guest_guard_and_certificate_before_fixture(self):
        workspace = Mock()
        workspace.guest.return_value.stdout = 'guest certificate'
        with patch.object(desktop.mac, 'execute', return_value=self.status), \
                patch.object(desktop.mac, 'Workspace', return_value=workspace), \
                patch.object(desktop.mac, 'local_certificate', return_value='different'), \
                patch.object(desktop.subprocess, 'Popen') as spawn, self.assertRaises(ValueError):
            desktop.check(self.state, 33093)
        guard = workspace.guest.call_args_list[0].args[0]
        for expected in ('192.0.2.10', 'native-panel/launch.sock', 'native-data/chrome', 'native-data/claude'):
            self.assertIn(expected, guard)
        spawn.assert_not_called()
