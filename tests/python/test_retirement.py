"""Retirement is advisory, with conservative pins and no partial approval list."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts/coordinator.py'


def fixture_environment():
    return {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}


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
        self.log = self.root.parent / 'gh.log'
        self.responses = self.root.parent / 'gh-responses.json'
        self.responses.write_text('{}')
        bin_dir = self.root.parent / 'bin'
        bin_dir.mkdir()
        self.gh = bin_dir / 'gh'
        self.gh.write_text(f'#!{sys.executable}\n' + '''
import json, os, pathlib, sys
args = sys.argv[1:]
assert args[:4] == ['api', 'graphql', '--hostname', 'github.com'], args
assert args.count('-f') == 3 and args.count('-F') == 1, args
assert args[5].startswith('query=query(') and 'mutation' not in args[5] and 'UPDATED_AT' in args[5]
assert os.environ['GH_PROMPT_DISABLED'] == os.environ['GH_NO_UPDATE_NOTIFIER'] == '1'
assert not sys.stdin.read()
repo = '/'.join(arg.split('=', 1)[1] for arg in args if arg.startswith(('owner=', 'name=')))
with open(os.environ['FAKE_GH_LOG'], 'a') as log:
    print(repo, file=log)
responses = json.loads(pathlib.Path(os.environ['FAKE_GH_RESPONSES']).read_text())
response = responses.get(repo, {'data': {'repository': {'pullRequests': {
    'nodes': [], 'pageInfo': {'hasNextPage': False}}}}})
if isinstance(response, str):
    print(response, file=sys.stderr)
    sys.exit(1)
print(json.dumps(response))
''')
        self.gh.chmod(0o700)
        self.env = dict(fixture_environment(), PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
                        FAKE_GH_LOG=str(self.log), FAKE_GH_RESPONSES=str(self.responses))

    def git(self, *args, cwd=None, **kwargs):
        return subprocess.run(['git', *args], cwd=self.root if cwd is None else cwd,
                              check=True, env=fixture_environment(), **kwargs)

    def init_history(self, *paths):
        self.git('init', '-q')
        if paths:
            self.git('add', *paths)
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-qm', 'Start', '--allow-empty')

    @staticmethod
    def pr(number, updated, branch='manual', head='example/library', created='2026-01-01T00:00:00Z', merged=None):
        return dict(number=number, headRefName=branch, headRepository=None if head is None else {'nameWithOwner': head},
                    createdAt=created, updatedAt=updated, mergedAt=merged)

    @staticmethod
    def page(*nodes, more=False):
        return {'data': {'repository': {'pullRequests': {'nodes': nodes, 'pageInfo': {'hasNextPage': more}}}}}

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
                              capture_output=True, text=True, timeout=20, env=self.env)

    def repositories(self, out):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        section = out.stdout.split('Declared repositories:\n', 1)[1].split('Manual topics and closed STATE rows:', 1)[0].rstrip()
        self.assertEqual(section.count('unattributed:'), 1)
        return section

    def test_fixture_git_ignores_inherited_repository_location(self):
        foreign = self.root.parent / 'foreign'
        foreign.mkdir()
        self.git('init', '-q', cwd=foreign)
        (foreign / 'tracked').write_text('developer work\n')
        self.git('add', 'tracked', cwd=foreign)
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-qm', 'Existing work', cwd=foreign)
        index = foreign / '.git/index'
        before = index.read_bytes(), self.git('rev-parse', 'HEAD', cwd=foreign, capture_output=True).stdout
        with mock.patch.dict(os.environ, GIT_DIR=str(foreign / '.git'), GIT_WORK_TREE=str(foreign),
                             GIT_INDEX_FILE=str(index), GIT_COMMON_DIR=str(foreign / '.git')):
            self.init_history('STATE.md')
            self.assertEqual(self.git('ls-files', cwd=self.root, capture_output=True).stdout, b'STATE.md\n')
            self.assertEqual(before, (index.read_bytes(), self.git('rev-parse', 'HEAD', cwd=foreign,
                                                                   capture_output=True).stdout))

    def test_declared_inventory_counts_distinct_lanes_without_dating(self):
        self.config.write_text('## Repositories\n| Repo | Checkout |\n|---|---|\n'
                               '| `example/atlas` (Atlas Launch), ours | checkout |\n'
                               '| example/beacon, example/cinder, external | checkout |\n'
                               '| example/atlas, example/delta, example/ember, example/fir | checkout |\n'
                               '\n| stranger/loose-row | not part of the table |\n'
                               '## Repos\n| Repo | Checkout |\n|---|---|\n| stranger/tool | checkout |\n')
        self.state.write_text('# State\n## Closed lanes\n| Lane | Description | State | Next | Launch |\n'
                              '| W2 | closed | Closed | none | `atlas-launch-901` |\n'
                              '| beacon-3 | done | Closed | none | Manual |\n'
                              '## Plans in flight\n| stranger/tool | not a declaration |\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        for i in range(11, 461):
            (lanes / f'W{i}.record.md').write_text(f'lane: W{i}\ntitle: Ideas: check this\nprs: example/atlas#{i}\n')
            (lanes / f'W{i}-prompt.md').write_text('No project metadata here.\n')
        (lanes / 'W3.record.md').write_text('lane: W3\nprs: [example/atlas#51, example/beacon#42]\n')
        (lanes / 'W3-foreign.md').write_text('Project: stranger/atlas\n')
        (lanes / 'W4.record.md').write_text('lane: W4\ntitle: Beacon: title only\n')
        (lanes / 'W5.record.md').write_text('lane: W5\nprs: stranger/beacon#91\n')
        (lanes / 'W6-prompt.md').write_text('# Scope\n`docs/readme.md`\n')
        (self.root / 'reports/W11-REPORT.md').write_text('Last activity: 2026-12-15\n')
        # A ledger task number can coincide with a local lane or have no local
        # lane at all. Neither case is evidence that it belongs to that repo.
        ledger = self.root / 'OPEN-ITEMS.json'
        ledger.write_text(json.dumps({'version': 1, 'items': [
            {'id': f'gate-{i}', 'kind': 'gate', 'subject': {
                'task': {'project': 'atlas', 'number': i}, 'card_hash': 'a' * 64},
             'actor': 'owner', 'action': 'answer'} for i in (4, 7)
        ]}))
        self.init_history('OPEN-ITEMS.json')
        out = self.audit('--references-reviewed')
        section = self.repositories(out)
        self.assertEqual([line.split('; activity:')[0] for line in section.splitlines() if line.startswith('- ')], [
            "- 'example/atlas': 452 lanes", "- 'example/beacon': 1 lane", "- 'example/cinder': 0 lanes",
            "- 'example/delta': 0 lanes", "- 'example/ember': 0 lanes", "- 'example/fir': 0 lanes",
        ])
        self.assertIn("unattributed: 4 (examples: 'lanes/W3-foreign.md', 'lanes/W4.record.md', 'lanes/W5.record.md')", section)
        self.assertNotIn('2026-12-15', section)
        self.assertNotIn('Mark ', out.stdout)
        self.assertIn('Archive STATE.md:4', out.stdout)
        ledger.unlink()
        self.assertEqual(self.repositories(self.audit('--references-reviewed')), section)
        manual = ('--references-reviewed', '--topic', 'atlas', '2026-09-16', 'manual.md:2')
        out = self.audit(*manual)
        self.assertEqual(self.repositories(out), section)
        self.assertIn("Mark 'atlas' retired", out.stdout)
        out = self.audit(*manual, '--pin', 'atlas', 'active lookup')
        self.assertEqual(self.repositories(out), section)
        self.assertNotIn("Mark 'atlas' retired", out.stdout)
        self.assertIn("held by 'active lookup'", out.stdout)

    def test_state_counts_prs_only_from_dedicated_columns(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n'
                               '| example/library, example/beacon, example/cinder, example/delta |\n')
        self.state.write_text('## Open lanes\n| Lane | Description | Launch | PRs |\n|---|---|---|---|\n'
                              '| W7 | depends on example/beacon#901 and '
                              '[upstream](https://github.com/example/delta/pull/903) | `library-42` | |\n'
                              '| W8 | done | Manual | https://github.com/example/beacon/pull/17 |\n')
        self.init_history('STATE.md')
        self.state.write_text('## Closed lanes\n| Lane | Description | Launch | **PR** |\n|---|---|---|---|\n'
                              '| W7 | depends on https://github.com/example/beacon/pull/901 | `library-42` | |\n'
                              '| W9 | work; Project: cinder | Manual | example/library#31 |\n')
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertIn("'example/library': 2 lanes", section)
        self.assertIn("'example/beacon': 1 lane;", section)
        self.assertIn("'example/cinder': 1 lane;", section)
        self.assertIn("'example/delta': 0 lanes", section)
        self.assertIn('unattributed: 0', section)

    def test_repository_inventory_reads_thousands_of_scoped_git_commits(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library, example/beacon |\n')
        self.state.write_text('## Closed lanes\n'
                              '| W7 | `library-42` closed in #42 and #43 | Closed | none | Manual |\n'
                              '| W11 | `beacon-44` closed in #44 | Closed | none | Manual |\n')
        suffix = '0123456789abcdef0123456789abcdef'
        self.responses.write_text(json.dumps({
            'example/library': self.page(
                self.pr(45, '2026-12-15T12:45:00Z', f'lane/library-45-{suffix}'),
                self.pr(42, '2026-12-15T12:42:00Z', f'lane/library-42-{suffix}')),
            'example/beacon': self.page(
                self.pr(44, '2026-12-15T12:44:00Z', f'lane/beacon-44-{suffix}', head='example/beacon')),
        }))
        count = 4_823
        parent = self.root.parent
        self.git('init', '-q', '--initial-branch=fixture', cwd=parent)
        data = bytearray()
        for i in range(count):
            row = '| W8 | closed work; Project: library | Closed | none | Manual |\n' if i == 0 else ''
            payload = ('# State\n## Closed lanes\n' + row + f'\nSnapshot {i}\n' + 'padding ' * 270
                       + '\n## Outcomes\n- W7: `library-45` closed in #45.\n').encode()
            data.extend(f'commit refs/heads/fixture\ncommitter Fixture <fixture@example.invalid> {i + 1} +0000\n'
                        f'data 6\nUpdate\nM 100644 inline coord/STATE.md\ndata {len(payload)}\n'.encode())
            data.extend(payload + b'\n')
            if i == 0:
                for root, lane in (('coord/', 9), ('', 10)):
                    record = f'lane: W{lane}\nprs: example/library#10\n\n'.encode()
                    if root:
                        # The deleted Markdown record's header still identifies it.
                        record += b'x' * (1024 * 1024)
                    data.extend(f'M 100644 inline {root}lanes/W{lane}.record.md\ndata {len(record)}\n'.encode() + record + b'\n')
            if i == count - 1:
                data.extend(b'D coord/lanes/W9.record.md\n')
            data.extend(b'\n')
        self.git('fast-import', '--quiet', input=data, cwd=parent, capture_output=True)
        self.git('config', 'log.showRoot', 'false', cwd=parent)
        index = parent / '.git/index'
        self.assertFalse(index.exists())
        out = self.audit('--references-reviewed')
        section = self.repositories(out)
        self.assertIn("'example/library': 2 lanes; activity: 2026-12-15 UTC, https://github.com/example/library/pull/42; active", section)
        self.assertIn('unattributed: 2', section)
        self.assertFalse(index.exists())
        self.log.unlink()
        out = self.audit('--references-reviewed', patch='retirement.MAX_STATE_PR_REFS = 1')
        section = self.repositories(out)
        self.assertIn("'example/library': 2 lanes; activity: not checked (STATE PR evidence limit reached)", section)
        self.assertIn("'example/beacon': 0 lanes; activity: 2026-12-15 UTC, https://github.com/example/beacon/pull/44; active", section)
        self.assertIn('unattributed: 2', section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/beacon'])
        out = self.audit('--references-reviewed', patch='retirement.MAX_HISTORY_PATH_BYTES = 16')
        section = self.repositories(out)
        self.assertIn("'example/library': lane count not checked", section)
        self.assertIn('Git path history size limit reached', section)
        self.assertIn('Archive STATE.md:3', out.stdout)
        out = self.audit('--references-reviewed', patch='retirement.MAX_HISTORY_BYTES = 1024 * 1024')
        section = self.repositories(out)
        self.assertIn("'example/library': lane count not checked", section)
        self.assertIn('Git attribution history size limit reached', section)

    def test_repository_declarations_keep_text_outside_html_comments(self):
        self.config.write_text('## Repositories <!-- declaration -->\n| Repo | Checkout |\n|---|---|\n'
                               '<!-- | example/hidden | ignored | -->\n'
                               '| example/library | checkout <!-- ignored | extra --> |\n'
                               '<!-- multi\n| example/hidden | ignored |\n'
                               '-->| example/beacon | checkout | <!-- trailing -->\n'
                               '```md\n<!-- unclosed comment inside code\n'
                               '| example/hidden | ignored |\n```\n'
                               '## Repositories\n| Repo |\n|---|\n| example/atlas |\n')
        self.init_history()
        section = self.repositories(self.audit('--references-reviewed'))
        for repo in ('example/library', 'example/beacon', 'example/atlas'):
            self.assertIn(f"'{repo}': 0 lanes", section)
        self.assertNotIn('hidden', section)

    def test_numbered_report_changes_after_inventory_are_not_counted(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.init_history()
        report = self.root / 'reports/W9-REPORT.md'
        report.write_text('Project: library\n')
        self.assertIn("'example/library': 1 lane;", self.repositories(self.audit('--references-reviewed')))
        self.log.unlink()
        out = self.audit('--references-reviewed', patch=f'''
from pathlib import Path
original = retirement.reports
def change(*args):
    inventory = original(*args)
    Path({str(report)!r}).write_text('Project: unrelated\\n')
    return inventory
retirement.reports = change
''')
        section = self.repositories(out)
        self.assertIn('lane count not checked; activity: not checked (lane evidence incomplete)', section)
        self.assertIn('reports/W9-REPORT.md: changed since report inventory', section)
        self.assertFalse(self.log.exists())

    def test_numbered_worktree_evidence_added_during_scan_invalidates_inventory(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.init_history()
        (self.root / 'lanes').mkdir()
        (self.root / 'lanes/W8.record.md').write_text('lane: W8\nprs: example/library#8\n')
        for dirname, filename, detail in (
                ('reports', '9-evidence.json', 'numbered report entries changed during scan'),
                ('lanes', '9.record.md', 'numbered lane entries changed during scan')):
            with self.subTest(dirname=dirname):
                new = self.root / dirname / filename
                out = self.audit('--references-reviewed', patch=f'''
from pathlib import Path
original = retirement.artifact_hints
def add_during_read(path, *args):
    hints = original(path, *args)
    if path == 'lanes/W8.record.md':
        Path({str(new)!r}).write_text('new lane evidence')
    return hints
retirement.artifact_hints = add_during_read
''')
                section = self.repositories(out)
                self.assertIn('lane count not checked; activity: not checked (lane evidence incomplete)', section)
                self.assertIn(detail, section)
                self.assertFalse(self.log.exists())
                new.unlink()

    def test_unknown_numbered_reports_make_counts_and_activity_unchecked(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.init_history()
        (self.root / 'reports/9-run').mkdir()
        self.state.write_text('## Tasks\n| Task | PR |\n|---|---|\n| library-7 | example/library#7 |\n')
        self.responses.write_text(json.dumps({'example/library': self.page(self.pr(7, '2026-11-01T00:00:00Z'))}))
        self.assertIn('/pull/7; inactive', self.repositories(self.audit('--references-reviewed')))
        self.log.unlink()
        out = self.audit('--references-reviewed', patch='''
original = retirement.directory
def deny(name, parent):
    if name == '9-run':
        raise PermissionError(name)
    return original(name, parent)
retirement.directory = deny
''')
        self.assertIn("'reports/9-run': unreadable directory", out.stdout)
        (self.root / 'reports/10-evidence.json').symlink_to('missing')
        linked = self.audit('--references-reviewed')
        self.assertIn("'reports/10-evidence.json': symlink", linked.stdout)
        for scan in (out, linked):
            section = self.repositories(scan)
            self.assertIn('lane count not checked; activity: not checked (lane evidence incomplete)', section)
            self.assertIn("unattributed: not checked ('unknown numbered report entries')", section)
            self.assertNotIn('/pull/7', section)
        self.assertFalse(self.log.exists())

    def test_numbered_json_artifacts_without_evidence_object_do_not_block_activity(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library, example/beacon |\n')
        reports = self.root / 'reports'
        unrelated = {
            'W10-evidence.json': '{"transcript":{"evidence":{"pr":"example/library#10"}}}',
            'W11-review-evidence.json': '{"findings":[],"summary":"Reviewed"}',
            'W12-command-web-evidence.json': '{"command":"status","output":"example/library#10"}',
            'W13-publication-evidence.json': '{"url":"https://github.com/example/library/pull/10"}',
            'W14-spike-evidence.json': '[]',
            'W15-github-evidence.json': '[{"evidence":{"pr":"example/library#10"}}]',
            'W16-command-evidence.json': '{"evidence":"captured stdout"}',
            'W17-review-evidence.json': '{"entry":1,"entry":2}',
            'W20-capture-evidence.json': '{"evidence":{"pr":"example/library#10"},"sample":NaN}',
        }
        for name, data in unrelated.items():
            (reports / name).write_text(data)
        (reports / '18-evidence.json').write_text('{"evidence":{"pr":"example/library#8"}}')
        (reports / '19-evidence.json').write_text('{"evidence":{"pr":"example/beacon#9"}}')
        self.init_history('reports')
        (reports / 'W14-spike-evidence.json').unlink()  # Historic-only non-record.
        self.responses.write_text(json.dumps({
            'example/library': self.page(self.pr(10, '2026-12-15T01:00:00Z'), self.pr(8, '2026-12-15T00:00:00Z')),
            'example/beacon': self.page(self.pr(9, '2026-12-15T00:00:00Z', head='example/beacon')),
        }))
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertIn('https://github.com/example/library/pull/8; active', section)
        self.assertIn('https://github.com/example/beacon/pull/9; active', section)
        self.assertNotIn('malformed numbered PR evidence', section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/beacon', 'example/library'])

    def test_malformed_numbered_pr_evidence_blocks_an_older_activity_claim(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.state.write_text('## Tasks\n| Task | PR |\n|---|---|\n| library-7 | example/library#7 |\n')
        evidence = self.root / 'reports/9-evidence.json'
        evidence.write_text('{"evidence":{"summary":"No PR yet"}}')
        self.responses.write_text(json.dumps({'example/library': self.page(
            self.pr(9, '2026-12-15T00:00:00Z'), self.pr(8, '2026-12-14T00:00:00Z'),
            self.pr(7, '2026-11-01T00:00:00Z'))}))
        self.init_history('reports/9-evidence.json')
        self.assertIn('/pull/7; inactive', self.repositories(self.audit('--references-reviewed')))
        self.log.unlink()
        for bad in ('{"evidence":{"summary":"No PR yet","pr":null}}',
                    '{"evidence":{"pr":"not a PR"}}',
                    '{"evidence":{"pr":"example/library#8","pr":"example/library#9"}}'):
            evidence.write_text(bad)
            self.assertIn('not checked (malformed numbered PR evidence)', self.repositories(self.audit('--references-reviewed')))
        # A later non-object duplicate may not hide an object-shaped evidence record.
        evidence.write_text('{"evidence":{"pr":"example/library#8"},"evidence":false}')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-qam', 'Ambiguous evidence')
        for exists in (True, False):
            if not exists:
                evidence.unlink()
            section = self.repositories(self.audit('--references-reviewed'))
            self.assertIn("'example/library': 0 lanes; activity: not checked (malformed numbered PR evidence)", section)
            self.assertNotIn('/pull/7', section)
        self.assertFalse(self.log.exists())

    def test_attributed_malformed_evidence_only_blocks_its_repository(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library, example/beacon |\n')
        self.state.write_text('## Tasks\n| Task | PR |\n|---|---|\n| beacon-7 | example/beacon#7 |\n')
        (self.root / 'reports/9-evidence.json').write_text('{"project":"library","evidence":{"pr":null}}')
        self.init_history()
        self.responses.write_text(json.dumps({'example/beacon': self.page(
            self.pr(7, '2026-12-15T00:00:00Z', head='example/beacon'))}))
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertIn("'example/library': 1 lane; activity: not checked (malformed numbered PR evidence)", section)
        self.assertIn("'example/beacon': 0 lanes; activity: 2026-12-15 UTC, https://github.com/example/beacon/pull/7; active",
                      section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/beacon'])

    def test_head_is_rechecked_after_reading_worktree_lane_evidence(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.init_history()
        (self.root / 'lanes').mkdir()
        out = self.audit('--references-reviewed', patch=f'''
from pathlib import Path
import subprocess
root = Path({str(self.root)!r})
original = retirement.current_lane_hints
def move_head(*args):
    yield from original(*args)
    record = root / 'lanes/W9.record.md'
    record.write_text('lane: W9\\nprs: example/library#9\\n')
    assert not any(key.startswith('GIT_') for key in retirement.os.environ)
    subprocess.run(['git', 'add', str(record)], cwd=root, check=True)
    subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-qm', 'Add lane'], cwd=root, check=True)
    record.unlink()
retirement.current_lane_hints = move_head
''')
        section = self.repositories(out)
        self.assertIn('lane count not checked; activity: not checked (lane evidence incomplete)', section)
        self.assertIn('Git HEAD changed during scan', section)
        self.assertFalse(self.log.exists())

    def test_unavailable_history_does_not_report_a_complete_lane_count(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        (self.root / 'reports/W9-REPORT.md').write_text('Project: library\n')
        for init, why in ((False, 'no Git repository for lane history'), (True, 'no Git HEAD for lane history')):
            with self.subTest(init=init):
                if init:
                    self.git('init', '-q')
                out = self.audit('--references-reviewed')
                section = self.repositories(out)
                self.assertIn("'example/library': lane count not checked", section)
                self.assertIn(f'unattributed: not checked ({why!r})', section)
                self.assertIn('activity: not checked (lane evidence incomplete)', section)
                self.assertIn('Archive STATE.md:3', out.stdout)
        self.assertFalse(self.log.exists())

    def test_activity_uses_pr_times_and_only_coordinator_lane_identity(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n'
                               '| example/library, example/beacon, example/cinder |\n')
        self.state.write_text('## Tasks\n| Lane | Description | Launch | PRs |\n|---|---|---|---|\n'
                              '| W7 | unrelated issue #901; depends on example/library#901 | `library-42` | |\n'
                              '| beacon-3 | work | Manual | |\n'
                              '| W4 | another lane | Manual | example/cinder#9 |\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        (lanes / 'W3.record.md').write_text('lane: W3\nprs: example/library#17\n')
        (lanes / 'W9.record.md').write_text('lane: W10\nprs: example/library#901\n')
        launch_branch = 'lane/build-123-abcdABCD-0abc-0abc-0abc-123456789abc'
        (lanes / '9-launch.json').write_text(json.dumps({'name': 'build-123', 'branch': launch_branch,
                                                       'controller_base': {'origin': 'https://github.com/example/library.git'}}))
        (self.root / 'reports/5-evidence.json').write_text(json.dumps({'evidence': {
            'pr': 'https://github.com/example/cinder/pull/8'}}))
        self.init_history('lanes/W3.record.md', 'lanes/9-launch.json')
        (lanes / 'W3.record.md').unlink()
        (lanes / '9-launch.json').unlink()
        self.responses.write_text(json.dumps({
            'example/library': self.page(
                self.pr(901, '2026-12-14T00:00:00Z', 'lane/library-999-abcd'),
                self.pr(902, '2026-12-13T00:00:00Z', 'lane/library-42-cafe', head='other/library'),
                self.pr(900, '2026-09-17T00:30:00+02:00', 'lane/library-42-beef'),
                self.pr(17, '2026-09-15T00:00:00Z', head=None, merged='2026-09-15T00:00:00Z'),
                self.pr(18, '2026-09-01T00:00:00Z', launch_branch)),
            'example/beacon': self.page(
                self.pr(22, '2026-12-15T12:00:00Z', launch_branch, head='example/beacon'),
                self.pr(21, '2026-12-15T00:00:00Z', 'lane/library-42-beef', head='example/beacon'),
                self.pr(20, '2026-12-14T00:00:00Z', 'lane/beacon-3', head='example/beacon', created='2026-12-14T00:00:00Z')),
            'example/cinder': self.page(self.pr(8, '2026-12-10T00:00:00Z', head=None),
                                        self.pr(9, '2026-12-10T00:00:00Z', head=None)),
        }))

        def snapshot():
            # Check coordinator data, refs and index, not filesystem timestamps.
            worktree = {}
            for path in self.root.rglob('*'):
                relative = path.relative_to(self.root)
                if relative.parts[0] == '.git':
                    continue
                if path.is_symlink():
                    worktree[relative] = path.readlink()
                else:
                    worktree[relative] = None if path.is_dir() else path.read_bytes()
            refs = self.git('show-ref', '--head', capture_output=True).stdout
            return worktree, refs, (self.root / '.git/index').read_bytes()

        before = snapshot()
        out = self.audit('--references-reviewed')
        self.assertEqual(before, snapshot())
        self.assertIn('2026-09-16 UTC, https://github.com/example/library/pull/900; inactive (retirement candidate only)',
                      self.repositories(out))
        self.assertIn('2026-12-14 UTC, https://github.com/example/beacon/pull/20; active', out.stdout)
        self.assertIn('2026-12-10 UTC, https://github.com/example/cinder/pull/9; active', out.stdout)
        self.assertNotIn('example/library', out.stdout.split('Exact-list approval checklist', 1)[1])
        self.assertEqual(self.log.read_text().splitlines(), ['example/beacon', 'example/cinder', 'example/library'])
        self.assertIn('/pull/900; active', self.audit('--repo-idle-days', '91').stdout)
        self.assertEqual(self.audit('--repo-idle-days', '0').returncode, 2)

        # Direct references and exact launch branches can also win without STATE matches.
        self.responses.write_text(json.dumps({
            'example/library': self.page(self.pr(17, '2026-09-15T00:00:00Z', head=None, merged='2026-09-15T00:00:00Z')),
            'example/cinder': self.page(self.pr(8, '2026-12-10T00:00:00Z', head=None)),
        }))
        out = self.audit()
        self.assertIn('2026-09-15 UTC, https://github.com/example/library/pull/17; inactive', out.stdout)
        self.assertIn('2026-12-10 UTC, https://github.com/example/cinder/pull/8; active', out.stdout)
        self.assertNotIn('retirement candidate only', out.stdout)
        self.responses.write_text(json.dumps({'example/library': self.page(
            self.pr(18, '2026-09-01T00:00:00Z', launch_branch))}))
        self.assertIn('2026-09-01 UTC, https://github.com/example/library/pull/18; inactive', self.audit().stdout)

    def test_busy_repositories_find_lane_prs_on_first_page(self):
        self.config.write_text('## Repositories\n| Repo | Project |\n|---|---|\n'
                               '| example/library | library-tools |\n| example/beacon | beacon |\n')
        suffix = '12345678-1234-1234-1234-123456789012'
        rows, responses = [], {}
        for repo, project, count, date, state in (
            ('example/library', 'library-tools', 147, '2026-11-15', 'MERGED'),
            ('example/beacon', 'beacon', 289, '2026-11-16', 'CLOSED'),
        ):
            if project == 'library-tools':
                rows.extend(f'| {project}-{n} | Manual |' for n in range(1, count + 1))
            else:
                rows.extend(f'| W{n} | `lane start {project}-{n}` |' for n in range(1, count + 1))
            prefix = f'lane/{project}-'
            nodes = [
                self.pr(2002, '2026-12-15T01:00:00Z', 'feature', head=repo),
                self.pr(2001, '2026-12-14T01:00:00Z', f'{prefix}{count + 1}-{suffix}', head=repo),
                dict(self.pr(2000, f'{date}T01:00:00Z', f'{prefix}{count}-{suffix}', head=repo,
                             merged=f'{date}T00:00:00Z' if state == 'MERGED' else None), state=state),
            ]
            for n in range(1, 98):
                timestamp = (dt.datetime(2026, 11, 14, tzinfo=dt.timezone.utc) - dt.timedelta(hours=n)).isoformat()
                nodes.append(dict(self.pr(n, timestamp, f'{prefix}{n}-{suffix}', head=repo), state='CLOSED'))
            responses[repo] = self.page(*nodes, more=True)
        self.state.write_text('## Open lanes\n| Lane | Launch |\n|---|---|\n' + '\n'.join(rows) + '\n')
        self.init_history('STATE.md')
        self.responses.write_text(json.dumps(responses))
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertIn("'example/library': 147 lanes; activity: 2026-11-15 UTC, "
                      'https://github.com/example/library/pull/2000; inactive', section)
        self.assertIn("'example/beacon': 289 lanes; activity: 2026-11-16 UTC, "
                      'https://github.com/example/beacon/pull/2000; active', section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/beacon', 'example/library'])
        override = self.repositories(self.audit('--references-reviewed', '--repo-idle-days', '31'))
        self.assertIn('https://github.com/example/library/pull/2000; active', override)

    def test_busy_repo_links_bare_state_pr_to_same_repo_task_branch(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        suffix = '0123456789abcdef0123456789abcdef'
        wanted = self.pr(1357, '2026-12-15T12:41:00Z', f'lane/library-156-{suffix}',
                         merged='2026-12-15T12:39:00Z')
        nodes = [
            self.pr(1362, '2026-12-15T12:51:00Z', f'lane/library-160-{suffix}'),
            self.pr(1361, '2026-12-15T12:50:00Z', f'lane/library-999-{suffix}'),
            self.pr(1360, '2026-12-15T12:48:00Z', f'lane/library-157-{suffix}'),
            self.pr(1359, '2026-12-15T12:46:00Z', f'lane/library-158-{suffix}', head='other/library'),
            self.pr(1358, '2026-12-15T12:44:00Z', 'feature'),
            wanted,
            self.pr(1356, '2026-12-15T12:40:00Z', f'lane/library-155-{suffix}'),
        ]
        for n in range(1, 94):
            timestamp = (dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc) - dt.timedelta(hours=n)).isoformat()
            nodes.append(self.pr(n, timestamp, 'feature'))
        self.responses.write_text(json.dumps({'example/library': self.page(*nodes, more=True)}))
        history = ('## Closed lanes\n| Lane | What | State | Next | Launch |\n|---|---|---|---|---|\n'
                   + ''.join(f'| W{n} | Project: library | Closed | none | Manual |\n' for n in range(1, 290)))
        self.state.write_text(history.replace('| W56 | Project: library |',
                                             '| W56 | Shipped `library-156` in #1357; Project: library |'))
        self.init_history('STATE.md')
        legacy = self.state.read_text()
        legacy += ('\n## Outcomes\n- **W55**: `library-155` closed in #1356.\n'
                   '- **W58**: `library-158` landed in #1359.\n'
                   '- **W59**: `library-159` references #1360, #1358.\n'
                   '- **W60**: `library-160` references [#1362](https://github.com/other/library/pull/1362 "Upstream").\n'
                   '- Note: consider library-999 and #1361 later.\n')
        expected = '2026-12-15 UTC, https://github.com/example/library/pull/1357; active'
        # Control: an explicit launch ID already handles this compact branch and page shape.
        self.state.write_text(legacy.replace('Shipped `library-156` in #1357; Project: library | Closed | none | Manual',
                                             'Project: library | Closed | none | `library-156`'))
        self.assertIn(expected, self.repositories(self.audit('--references-reviewed')))
        # The same PR should be found when the launch ID only appears in the older row text.
        self.state.write_text(legacy)
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertIn("'example/library': 289 lanes; activity: " + expected, section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/library'] * 2)

        # A labeled outcome note also supplies evidence when no table row matches.
        nodes[nodes.index(wanted)] = dict(wanted, headRefName='feature')
        self.responses.write_text(json.dumps({'example/library': self.page(*nodes, more=True)}))
        self.assertIn('/pull/1356; active', self.repositories(self.audit('--references-reviewed')))

    def test_pr_read_errors_and_call_budget_preserve_other_rows(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n'
                               '| example/auth, example/offline, example/ok, example/skipped |\n')
        self.init_history()
        self.responses.write_text(json.dumps({'example/auth': 'Run gh auth login or set GH_TOKEN=do-not-echo',
                                              'example/offline': 'dial tcp: no such host: private details'}))
        section = self.repositories(self.audit('--references-reviewed', patch='retirement.PR_READ_LIMIT = 3'))
        for repo, status in (('auth', 'not checked (gh not signed in or unauthorized)'),
                             ('offline', 'not checked (GitHub unreachable or timed out)'),
                             ('ok', 'no matching lane PR found'), ('skipped', 'not checked (GitHub PR read budget reached)')):
            self.assertIn(f"'example/{repo}': 0 lanes; activity: {status}", section)
        self.assertNotIn('do-not-echo', section)
        self.assertNotIn('private details', section)
        self.assertEqual(self.log.read_text().splitlines(), ['example/auth', 'example/offline', 'example/ok'])

        # Hide any system gh, but leave git available for the local history scan.
        self.gh.unlink()
        self.gh.with_name('git').symlink_to(shutil.which('git'))
        self.env['PATH'] = str(self.gh.parent)
        section = self.repositories(self.audit('--references-reviewed'))
        self.assertEqual(section.count('not checked (gh not installed)'), 4)

    def test_pr_page_limit_and_invalid_data_never_guess(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.state.write_text('## Tasks\n| Lane | Launch |\n|---|---|\n'
                              '| [`library-7`](records/library-17) | Manual |\n')
        self.init_history()
        lane = self.pr(1, '2026-09-10T00:00:00Z', 'lane/library-7-dead')
        foreign = self.pr(2, '2026-09-09T00:00:00Z')
        for response, expected in (
            (self.page(lane, foreign, more=True), '/pull/1; inactive'),
            (self.page(lane, dict(foreign, headRefName='lane/library-7-older', headRepository=None)), '/pull/1; inactive'),
            (self.page(dict(lane, number=3, updatedAt='2026-12-15T00:00:00Z', headRepository=None), lane),
             'not checked (possible latest lane PR has an unknown head repository)'),
            (self.page(foreign, dict(foreign, number=3), more=True), 'not checked (latest lane PR not established'),
            (self.page(lane, dict(foreign, updatedAt=lane['updatedAt']), more=True),
             'not checked (latest lane PR not established'),
            (self.page(foreign, lane), 'not checked (incomplete or invalid GitHub PR data)'),
            (self.page(lane, lane), 'not checked (incomplete or invalid GitHub PR data)'),
            (self.page(dict(lane, updatedAt='2026-09-10')), 'not checked (incomplete or invalid GitHub PR data)'),
            (self.page(dict(lane, mergedAt='2026-09-11T00:00:00Z')), 'not checked (incomplete or invalid GitHub PR data)'),
            (self.page(lane, foreign, lane), 'not checked (incomplete or invalid GitHub PR data)'),
            (self.page(lane, more=True), 'not checked (incomplete or invalid GitHub PR data)'),
            ({'data': {'repository': None}}, 'not checked (incomplete or invalid GitHub PR data)'),
            (dict(self.page(lane), errors=[{'message': 'partial error'}]),
             'not checked (incomplete or invalid GitHub PR data)'),
        ):
            with self.subTest(response=response):
                self.responses.write_text(json.dumps({'example/library': response}))
                out = self.audit('--references-reviewed', patch='retirement.PR_PAGE_SIZE = 2')
                self.assertIn(expected, self.repositories(out))

    def test_empty_sections_and_reference_review_guidance(self):
        self.state.write_text('# State\n')
        out = self.audit()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        for label in ('Unknown entries', 'Report groups >50 MB (largest first, logical bytes)',
                      'Old small groups (advisory, largest first, showing 0 of 0)',
                      'Declared repositories', 'Manual topics and closed STATE rows'):
            self.assertIn(f'{label}:\n  none found', out.stdout)
        self.assertIn('unattributed: not checked (no declared repositories)', out.stdout)
        self.assertIn('Approval checklist: not checked (live and indirect references not confirmed)', out.stdout)
        self.assertTrue(out.stdout.endswith('Next: reconcile live and indirect references, then rerun the same retirement-audit command with --references-reviewed.\n'))
        out = self.audit('--references-reviewed')
        self.assertIn('Exact-list approval checklist (not approval):\n  none found', out.stdout)
        (self.root / 'reports' / 'unreadable').symlink_to('missing')
        out = self.audit('--references-reviewed')
        for label in ('Report groups >50 MB (largest first, logical bytes)',
                      'Old small groups (advisory, largest first, showing 0 of 0)',
                      'Exact-list approval checklist (not approval)'):
            self.assertIn(f'{label}:\n  not checked (see Unknown entries)', out.stdout)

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
        self.assertIn('Exact-list approval checklist (not approval):\n  none found', out.stdout)

    def test_manual_topic_keeps_verified_report_hold_when_another_report_is_unreadable(self):
        self.config.write_text('## Repositories\n| Repo |\n|---|\n| example/library |\n')
        self.state.write_text('## Open lanes\n| W8 | ongoing | Active | owner | Manual |\n')
        reports = self.root / 'reports'
        (reports / '8-REPORT.md').write_text('Project: Same-Work\n')
        (reports / '9-REPORT.md').write_text('Project: Other-Work\n')
        self.init_history()
        args = ('--references-reviewed', '--topic', 'Same-Work', '2026-01-01', 'log.md:3',
                '--topic', 'Other-Work', '2026-01-01', 'log.md:4')
        hold = "'Same-Work': 348 days since substantive work; source 'log.md:3'; held by 'STATE.md:2'"
        out = self.audit(*args)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(hold, out.stdout)
        self.assertIn("Mark 'Other-Work' retired", out.stdout)
        out = self.audit(*args, patch='''
original = retirement.os.open
def deny(path, *args, **kwargs):
    if path == '9-REPORT.md':
        raise PermissionError(path)
    return original(path, *args, **kwargs)
retirement.os.open = deny
''')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(hold, out.stdout)
        self.assertIn("'Other-Work': 348 days since substantive work; source 'log.md:4'; "
                      'not checked (incomplete report-to-topic mappings)', out.stdout)
        self.assertNotIn('Mark ', out.stdout)
        self.assertIn('lane count not checked', out.stdout)

    def test_undecodable_numbered_topic_metadata_blocks_unheld_topics(self):
        path = self.root / 'reports' / '8-topic.json'
        args = ('--references-reviewed', '--topic', 'Same-Work', '2026-01-01', 'log.md')
        for data in ('{"project":"Same-Work"',
                     '{"project":"Same-Work","project":"Another-Topic"}',
                     '{"project":"Same-Work","other":NaN}'):
            with self.subTest(data=data):
                path.write_text(data)
                out = self.audit(*args)
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertIn('not checked (incomplete report-to-topic mappings)', out.stdout)
                self.assertNotIn("Mark 'Same-Work' retired", out.stdout)
        path.write_text('{"unrelated":true}')
        out = self.audit(*args)
        self.assertIn("Mark 'Same-Work' retired", out.stdout)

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
real_open = retirement.os.open

def open_entry(path, *args, **kwargs):
    if path in {'locked', 'locked-file'}:
        raise PermissionError(path)
    return real_open(path, *args, **kwargs)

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
