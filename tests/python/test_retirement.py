"""Retirement is advisory, with conservative pins and no partial approval list."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts/coordinator.py'


class RetirementTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name).resolve() / 'coord'
        self.root.mkdir()
        (self.root / 'reports').mkdir()
        self.state = self.root / 'STATE.md'
        self.state.write_text('# State\n## Closed lanes\n| W7 | shipped in #35 | Closed | none | Manual |\n')
        self.config = self.root / 'COORDINATION.md'
        self.config.write_text('# Coordination\n')

    def artifact(self, name, size):
        path = self.root / 'reports' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('wb') as stream:
            stream.truncate(size)

    def audit(self, *args, root=None):
        return subprocess.run([sys.executable, str(SCRIPT), 'retirement-audit', '--root', str(root or self.root),
                               '--today', '2026-12-15', *args], capture_output=True, text=True, timeout=20)

    def test_inventory_thresholds_order_exact_list_and_no_writes(self):
        self.artifact('8-REPORT.md', 30_000_000)
        self.artifact('8-evidence.json', 30_000_000)
        self.artifact('group/clip', 55_000_000)
        self.artifact('limit', 50_000_000)
        before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')}
        out = self.audit('--references-reviewed', '--topic', 'idle', '2026-09-16', 'old.md:8',
                         '--topic', 'recent', '2026-09-17', 'work.md:3')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertLess(out.stdout.index("'W8'"), out.stdout.index("'reports/group'"))
        self.assertIn("'idle': 90 days", out.stdout)
        self.assertNotIn('recent', out.stdout)
        self.assertNotIn('reports/limit', out.stdout)
        self.assertIn('Archive STATE.md:3', out.stdout)
        path = self.root / 'reports/8-evidence.json'
        s = path.stat()
        digest = hashlib.sha256(json.dumps((s.st_dev, s.st_ino, s.st_mode, s.st_size,
                                            s.st_mtime_ns, s.st_ctime_ns)).encode()).hexdigest()
        self.assertIn(f"'reports/8-evidence.json': 30000000 bytes, stat-sha256={digest}", out.stdout)
        self.assertEqual(before, {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')})

    def test_direct_typed_parked_and_indirect_pins(self):
        self.state.write_text(self.state.read_text() + '## Outcomes\n| O1 | untried | repo#35 |\n'
                              '## Decisions in force\n- Keep reports/group/clip.\n'
                              '## Retired topics\n- done — archive pointer and reactivation condition\n')
        items = [dict(id='parked', kind='gate', subject={'task': {'project': 'repo', 'number': 8},
                      'card_hash': 'a' * 64}, topic='held', actor='owner', action='answer',
                      not_before='2027-01-01T00:00:00Z')]
        (self.root / 'OPEN-ITEMS.json').write_text(json.dumps(dict(version=1, items=items)))
        for name in ('7-REPORT.md', '8-REPORT.md', 'group/clip', 'indirect/file'):
            self.artifact(name, 60_000_000)
        out = self.audit('--references-reviewed', '--topic', 'held', '2026-01-01', 'log.md',
                         '--topic', 'done', '2026-01-01', 'log.md', '--pin', 'indirect', 'live lane status')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("'W7': closed row at STATE.md:3; held by 'STATE.md:5'", out.stdout)
        for pointer in ('STATE.md:7', 'STATE.md:9', 'OPEN-ITEMS.json:parked', 'live lane status'):
            self.assertIn(f"held by '{pointer}'", out.stdout)
        self.assertIn('No candidates.', out.stdout)

    def test_configured_prefix_pins_numbered_reports_and_override_wins(self):
        self.artifact('8-REPORT.md', 60_000_000)
        self.state.write_text('# State\n## Open lanes\n| X8 | work | Active | owner: next | Manual |\n'
                              '| Z8 | other work | Active | owner: next | Manual |\n')
        sidecar = self.root / 'coordination.json'
        sidecar.write_text('{"lane_prefix": "X"}')
        for markdown, override, key, row in (
            ('# Coordination\n', (), 'X8', 3),
            ('Lane prefix: Y\n', (), 'X8', 3),
            ('Lane prefix: Y\n', ('--lane-prefix', 'Z'), 'Z8', 4),
        ):
            with self.subTest(markdown=markdown, override=override):
                self.config.write_text(markdown)
                out = self.audit('--references-reviewed', *override)
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertIn(f"held by 'STATE.md:{row}'", out.stdout)
                self.assertIn(f"'{key}': 60000000 bytes", out.stdout)
                self.assertNotIn('stat-sha256=', out.stdout)

    def test_unknown_never_prints_checklist(self):
        self.artifact('group/clip', 60_000_000)
        out = self.audit()
        self.assertEqual(out.returncode, 1)
        self.assertIn('60000000 bytes', out.stdout)
        self.assertNotIn('Exact-list approval checklist', out.stdout)
        ledger = self.root / 'OPEN-ITEMS.json'
        self.config.write_text('Open items: ledger\n')
        for contents, reason in ((None, 'missing'), ('{', 'Expecting')):
            if contents:
                ledger.write_text(contents)
            out = self.audit('--references-reviewed')
            self.assertEqual(out.returncode, 1)
            self.assertIn(reason, out.stdout)
            self.assertNotIn('Exact-list approval checklist', out.stdout)

    def test_symlinks_and_partial_scan(self):
        self.artifact('first/clip', 60_000_000)
        nested = self.root / 'reports/linked'
        nested.symlink_to(self.root / 'reports/first', target_is_directory=True)
        for root in (self.root, self.root.parent / 'alias' / 'coord'):
            if root != self.root:
                (self.root.parent / 'alias').symlink_to(self.root.parent, target_is_directory=True)
            out = self.audit('--references-reviewed', root=root)
            self.assertEqual(out.returncode, 1, out.stdout)
            self.assertNotIn('60000000', out.stdout)
        nested.unlink()
        for patch, reason in (
            ('retirement.MAX_ENTRIES = 1', 'traversal limit'),
            ('from pathlib import Path\nsidecar = Path(sys.argv[3]) / "coordination.json"\n'
             'sidecar.write_text(\'{"lane_prefix":"X"}\')\n'
             'def changed(*args):\n    sidecar.write_text(\'{"lane_prefix":"Y"}\')\n    return {}\n'
             'retirement.reports = changed', 'reference inputs changed'),
        ):
            cmd = f'import coordinator, retirement, sys\n{patch}\nraise SystemExit(coordinator.main())'
            out = subprocess.run([sys.executable, '-B', '-c', cmd, 'retirement-audit', '--root', str(self.root),
                                  '--references-reviewed'], cwd=SCRIPT.parent, capture_output=True, text=True,
                                 timeout=20)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            self.assertIn(reason, out.stdout)
            self.assertNotIn('Exact-list approval checklist', out.stdout)
