from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import renderer_check


class RendererCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proc = Path(temp.name)
        self.process('1', '1', 1, b'chrome')

    def process(self, pid, namespace, filters, args=b'chrome\0--type=renderer\0private'):
        path = self.proc / pid
        path.mkdir()
        (path / 'status').write_text(f'NSpid:\t{namespace}\nSeccomp:\t2\nSeccomp_filters:\t{filters}\n'
                                     'NoNewPrivs:\t1\nCapEff:\t0\nCapBnd:\t0\nUid:\t501 501 501 501\n')
        (path / 'cmdline').write_bytes(args)

    def test_browser_alone_does_not_prove_renderer_isolation(self):
        self.assertFalse(renderer_check.inspect(self.proc)['passed'])

    def test_all_renderers_must_have_nested_filters_and_pid(self):
        self.process('22', '22 3', 2)
        report = renderer_check.inspect(self.proc)
        self.assertTrue(report['passed'])
        self.assertNotIn('private', str(report))
        self.process('23', '23', 1)
        report = renderer_check.inspect(self.proc)
        self.assertFalse(report['passed'])
        self.assertFalse(report['checks']['additional_filter'])
        self.assertFalse(report['checks']['nested_pid'])

    def test_reject_disabled_sandbox(self):
        self.process('22', '22 3', 2, b'chrome\0--type=renderer\0--no-sandbox')
        self.assertFalse(renderer_check.inspect(self.proc)['passed'])

    def test_chromium_rewritten_process_title(self):
        self.process('141', '141 14 1', 2, b'/usr/lib/claude-desktop/claude-desktop --type=renderer --lang=en\0')
        self.assertTrue(renderer_check.inspect(self.proc)['passed'])
