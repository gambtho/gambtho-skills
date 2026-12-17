"""Retirement is advisory, with conservative pins and no partial approval list."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import socket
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

    def artifact(self, name, size, date='2026-12-15'):
        path = self.root / 'reports' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('wb') as stream:
            stream.truncate(size)
        ts = dt.datetime.fromisoformat(date).replace(tzinfo=dt.timezone.utc).timestamp()
        os.utime(path, (ts, ts))

    def audit(self, *args, root=None, patch=None):
        command = [sys.executable, '-B', str(SCRIPT)]
        if patch:
            command = [sys.executable, '-B', '-c',
                       f'import coordinator, retirement, sys\n{patch}\nraise SystemExit(coordinator.main())']
        return subprocess.run([*command, 'retirement-audit', '--root', str(root or self.root),
                               '--today', '2026-12-15', *args], cwd=SCRIPT.parent,
                              capture_output=True, text=True, timeout=20)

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

    def test_unknown_entries_only_hold_affected_groups(self):
        self.artifact('clean/clip', 61_000_000)
        self.artifact('linked/clip', 62_000_000)
        self.artifact('7-REPORT.md', 63_000_000)
        self.artifact('private/locked-file', 64_000_000)
        self.artifact('incomplete/small', 100, '2026-01-01')
        reports = self.root / 'reports'
        (reports / 'linked/dead').symlink_to('missing')
        (reports / 'linked/directory-link').symlink_to('../clean', target_is_directory=True)
        (reports / 'incomplete/locked').mkdir()
        self.state.write_text(self.state.read_text() + '| W9 | shipped | Closed | none | Manual |\n')
        # Simulate denied access for both files and directories, even when run as root.
        patch = '''
real_access = retirement.os.access
real_open = retirement.os.open

def access(path, *args, **kwargs):
    return path != 'locked-file' and real_access(path, *args, **kwargs)

def open_entry(path, *args, **kwargs):
    if path == 'locked':
        raise PermissionError(path)
    return real_open(path, *args, **kwargs)

retirement.os.access = access
retirement.os.open = open_entry
'''
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(reports / '7-socket'))
            out = self.audit('--references-reviewed', patch=patch)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('Unknown entries:', out.stdout)
        for path, kind, key in (
            ('linked/dead', 'symlink', 'reports/linked'),
            ('linked/directory-link', 'symlink', 'reports/linked'),
            ('7-socket', 'socket', 'W7'),
            ('private/locked-file', 'unreadable file', 'reports/private'),
            ('incomplete/locked', 'unreadable directory', 'reports/incomplete'),
        ):
            self.assertIn(f"- 'reports/{path}': {kind}; group '{key}' unknown", out.stdout)
        self.assertIn("'W7': closed row at STATE.md:3; unknown", out.stdout)
        self.assertIn('showing 0 of 0', out.stdout)
        checklist = out.stdout.split('Exact-list approval checklist')[1]
        self.assertIn("'reports/clean/clip': 61000000 bytes, stat-sha256=", checklist)
        self.assertIn("Archive STATE.md:4 ('W9')", checklist)
        for name in ('linked', 'W7', '7-REPORT.md', 'private', 'incomplete'):
            self.assertNotIn(name, checklist)

    def test_old_small_groups_ranked_capped_and_advisory(self):
        self.artifact('8-REPORT.md', 30_000_000, '2026-09-16T23:59:59')
        self.artifact('8-evidence.json', 20_000_000, '2026-09-01')
        self.artifact('old/nested/clip', 20_000_000, '2026-01-01')
        self.artifact('mixed/old', 10_000_000, '2026-01-01')
        self.artifact('mixed/recent', 1, '2026-09-17')
        for i in range(21):
            self.artifact(f'small-{i:02}.md', i, '2026-01-01')
        args = ('--pin', 'old', 'live lookup', '--topic', 'old', '2026-09-16', 'topic.md')
        out = self.audit('--references-reviewed', *args)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        view = out.stdout.split('Old small groups')[1].split('Topics and closed STATE rows:')[0]
        self.assertIn('showing 20 of 23', view)
        self.assertIn("'W8': 50000000 bytes across 2 files under reports/; newest file 90 days old; advisory only", view)
        self.assertIn("'reports/old': 20000000 bytes across 1 files under reports/; newest file 348 days old; held by 'live lookup'", view)
        self.assertLess(view.index("'W8'"), view.index("'reports/old'"))
        self.assertLess(view.index('small-20.md'), view.index('small-03.md'))
        self.assertNotIn('small-02.md', view)
        self.assertNotIn('reports/mixed', out.stdout)
        self.assertIn("'old': 90 days since substantive work; source 'topic.md'; held by 'live lookup'", out.stdout)
        self.assertNotIn('stat-sha256=', out.stdout)
        self.assertNotIn('Mark ', out.stdout)
        out = self.audit(*args)
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn('newest file 90 days old; unknown', out.stdout)
        self.assertNotIn('Exact-list approval checklist', out.stdout)

    def test_unsafe_root_and_global_scan_failure_still_block_entire_list(self):
        self.artifact('first/clip', 60_000_000)
        (self.root.parent / 'alias').symlink_to(self.root.parent, target_is_directory=True)
        out = self.audit('--references-reviewed', root=self.root.parent / 'alias' / 'coord')
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertNotIn('Exact-list approval checklist', out.stdout)
        for patch, reason in (
            ('retirement.MAX_ENTRIES = 1', 'traversal limit'),
            ('from pathlib import Path\nsidecar = Path(sys.argv[3]) / "coordination.json"\n'
             'sidecar.write_text(\'{"lane_prefix":"X"}\')\n'
             'def changed(*args):\n    sidecar.write_text(\'{"lane_prefix":"Y"}\')\n    return {}, []\n'
             'retirement.reports = changed', 'reference inputs changed'),
        ):
            out = self.audit('--references-reviewed', patch=patch)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            self.assertIn(reason, out.stdout)
            self.assertNotIn('Exact-list approval checklist', out.stdout)
