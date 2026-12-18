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

    def declare(self, *names):
        with self.config.open('a') as config:
            config.write('\n## Repositories\n| Repository | Checkout |\n|---|---|\n')
            for name in names:
                config.write(f'| {name if "/" in name else "example/" + name} | checkout |\n')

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

    def commit(self, date):
        env = dict(os.environ, GIT_AUTHOR_DATE=f'{date}T12:00:00Z', GIT_COMMITTER_DATE=f'{date}T12:00:00Z')
        subprocess.run(['git', 'add', '--', 'STATE.md', 'OPEN-ITEMS.json', 'lanes', 'reports'],
                       cwd=self.root, check=True, capture_output=True)
        subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        'commit', '-qm', 'Update activity'], cwd=self.root, env=env, check=True, capture_output=True)

    def six_week_fixture(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        (self.root / 'lanes').mkdir()
        self.config.write_text('Open items: ledger\n')
        self.declare('archive-scan', 'link-index', 'sample-pack', 'schema-notes', 'setup-wizard',
                     'cache-map', 'desktop-try', 'export-preview', 'format-guide', 'release-draft', 'search-view')
        ledger = self.root / 'OPEN-ITEMS.json'

        def items(*topics):
            ledger.write_text(json.dumps(dict(version=1, items=[
                dict(id=topic, kind='gate', subject={'task': {'project': topic, 'number': 30 + i},
                     'card_hash': 'a' * 64}, topic=topic, actor='owner', action='answer')
                for i, topic in enumerate(topics)])))

        current = ('# State\n## Plans in flight (required)\n'
                   '| Plan | Source | Outcome | Done | In progress | Next unstarted |\n'
                   '| Format guide | format.md | O1 | — | draft | — |\n')
        live = ('## Open lanes\n| W11 | Export preview; Project: export-preview; reports/11-REPORT.md | Active | work | Manual |\n'
                '## Decisions in force\n- Keep Cache map available.\n'
                '## Outcomes\n| O2 | Try desktop | untried | pending try | — |\n')
        self.state.write_text(current + '| Archive scan | scan.md | O3 | done | — | — |\n'
                              '| Link index | index.md | O4 | done | — | — |\n' + live +
                              '## Closed lanes\n'
                              '| W12 | Setup wizard; Project: setup-wizard | Closed | none | Manual |\n'
                              '| W13 | Cache map; Project: cache-map | Closed | none | Manual |\n'
                              '| W14 | Desktop try; Project: desktop-try; O2 | Closed | none | Manual |\n'
                              '| W15 | Search view; Project: search-view | Closed | none | Manual |\n')
        items('release-draft', 'schema-notes')
        (self.root / 'lanes/16-sample-pack.md').write_text('Project: sample-pack\n# Goal\nPrepare samples.\n')
        (self.root / 'reports/15-REPORT.md').write_text('Search work.\n')
        self.commit('2026-11-03')
        self.state.write_text(current + live)
        items('release-draft')
        self.commit('2026-11-10')
        (self.root / 'reports/15-REPORT.md').write_text('Search follow-up tried.\n')
        self.commit('2026-12-12')
        self.artifact('bundle/clip', 60_000_000, '2026-11-03')
        self.artifact('other/clip', 51_000_000, '2026-11-03')

    def test_six_week_activity_and_protections(self):
        self.six_week_fixture()
        # Use a different stat epoch so the content comparison cannot rely on index metadata.
        os.utime(self.root / 'lanes/16-sample-pack.md', (1_800_000_000, 1_800_000_000))
        before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')}
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        after = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')}
        self.assertEqual({p: meta for p, meta in before.items() if after.get(p) != meta}, {})
        self.assertEqual(after.keys(), before.keys())
        checklist = out.stdout.split('Exact-list approval checklist')[1]
        self.assertEqual(set(line.split("'")[1] for line in checklist.splitlines() if line.startswith('  - Mark ')),
                         {f'example/{name}' for name in ('archive-scan', 'link-index', 'sample-pack', 'schema-notes', 'setup-wizard')})
        for key, date, path in (('archive-scan', '2026-11-10', 'STATE.md:'),
                                ('format-guide', '2026-11-03', 'STATE.md:4'),
                                ('sample-pack', '2026-11-03', 'lanes/16-sample-pack.md'),
                                ('schema-notes', '2026-11-10', 'OPEN-ITEMS.json:schema-notes')):
            self.assertRegex(out.stdout, rf"'example/{key}': .*last activity {date}; source '[a-f0-9]+\^?:{path}")
        for key in ('cache-map', 'desktop-try', 'export-preview', 'format-guide', 'release-draft'):
            self.assertRegex(out.stdout, rf"'example/{key}': inactive; .*; held by ")
        # A recent commit to its report means it is not idle.
        self.assertIn("'example/search-view': active; 3 days", out.stdout)
        out = self.audit('--references-reviewed', '--inactive-days', '2')
        self.assertRegex(out.stdout, r"'example/search-view': inactive; 3 days .* source '[a-f0-9]+:reports/15-REPORT.md'; 1 lane; candidate")
        out = self.audit('--references-reviewed', '--topic', 'Sample-Pack', '2026-12-14', 'new.md',
                         '--pin', 'W12', 'live lookup')
        self.assertNotIn("Mark 'example/sample-pack'", out.stdout)
        self.assertRegex(out.stdout, r"'example/setup-wizard': .*held by 'live lookup'")

    def test_new_local_activity_is_not_dated_by_an_old_commit(self):
        self.six_week_fixture()
        prompt = self.root / 'lanes/16-sample-pack.md'
        prompt.write_text('Project: sample-pack\n# Goal\nNew uncommitted work.\n')
        self.state.write_text(self.state.read_text().replace('| Format guide | format.md | O1 | — | draft | — |\n', ''))
        out = self.audit('--references-reviewed')
        for key in ('sample-pack', 'format-guide'):
            self.assertIn(f"'example/{key}': not checked (undated evidence:", out.stdout)
            self.assertNotIn(f"Mark 'example/{key}'", out.stdout)
        (self.root / 'reports/31-REPORT.md').write_text('Updated notes for the former ledger task.\n')
        self.commit('2026-12-13')
        out = self.audit('--references-reviewed', '--inactive-days', '1')
        self.assertRegex(out.stdout, r"'example/schema-notes': inactive; 2 days .* source '[a-f0-9]+:reports/31-REPORT.md'; 1 lane; candidate")

    def test_explicit_dates_thresholds_and_no_mtime_without_git(self):
        self.declare('edge', 'older', 'undated', 'invalid', 'future', 'empty')
        self.state.write_text('# STATE\n')
        (self.root / 'lanes').mkdir()
        for i, key, date in ((1, 'edge', 'Date: 2026-11-24'), (2, 'older', 'Last activity: 2026-11-23'),
                             (3, 'undated', 'due 2026-10-01'), (4, 'invalid', 'Date: 2026-11-99'),
                             (5, 'future', 'Date: 2026-12-16')):
            folder = 'reports' if i % 2 else 'lanes'
            (self.root / folder / f'{i}-note.md').write_text(f'Project: {key}\n{date}\n')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("'example/older': inactive; 22 days since substantive work; last activity 2026-11-23; source 'lanes/2-note.md'; 1 lane; candidate", out.stdout)
        self.assertIn("'example/edge': active; 21 days", out.stdout)
        for key in ('undated', 'future', 'invalid', 'empty'):
            self.assertIn(f"'example/{key}': not checked", out.stdout)
        self.assertIn('no Git history', out.stdout)
        for days, expected in ((21, False), (20, True)):
            out = self.audit('--references-reviewed', '--inactive-days', str(days))
            self.assertEqual("Mark 'example/edge'" in out.stdout, expected)
        self.assertEqual(self.audit('--inactive-days', '-1').returncode, 2)
        self.declare('name')
        self.assertEqual(self.audit('--topic', 'name', '2026-10-01', 'note',
                                    '--topic', 'NAME', '2026-10-01', 'note').returncode, 1)

    def deep_history_fixture(self):
        self.declare('held-topic', 'retire-me', 'recent-work')
        count = 4_300
        subprocess.run(['git', 'init', '-q', '--initial-branch=fixture'], cwd=self.root, check=True)
        start = dt.datetime(2026, 11, 3, tzinfo=dt.timezone.utc)
        span = dt.timedelta(days=41)
        base = ('# State\n## Open lanes\n| W8 | Held topic; Project: held-topic | Active | work | Manual |\n'
                '## Closed lanes\n')
        data = bytearray()
        for i in range(count):
            when = int((start + span * i / (count - 1)).timestamp())
            content = base
            if i == 0:
                content += '| W6 | Retire me; Project: retire-me | Closed | none | Manual |\n'
            if i < count - 1:
                content += '| W7 | Recent work; Project: recent-work | Closed | none | Manual |\n'
            # More than 8 MiB of snapshots without changing the unchanged rows' activity.
            content += f'\nSnapshot {i}\n' + 'padding ' * 270 + '\n'
            payload = content.encode()
            data.extend(f'commit refs/heads/fixture\ncommitter Fixture <fixture@example.invalid> {when} +0000\n'
                        f'data 6\nUpdate\nM 100644 inline STATE.md\ndata {len(payload)}\n'.encode())
            data.extend(payload + b'\n')
        subprocess.run(['git', 'fast-import', '--quiet'], input=data, cwd=self.root, check=True, capture_output=True)
        subprocess.run(['git', 'checkout', 'HEAD', '--', 'STATE.md'], cwd=self.root, check=True, capture_output=True)
        seen = subprocess.check_output(['git', 'rev-list', '--count', 'HEAD', '--', 'STATE.md'], cwd=self.root)
        self.assertEqual(int(seen), count)

    def test_thousands_of_state_commits_are_checked(self):
        self.deep_history_fixture()
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotIn('Automatic projects: not checked', out.stdout)
        self.assertRegex(out.stdout, r"'example/retire-me': inactive; 42 days .*; candidate")
        self.assertRegex(out.stdout, r"'example/held-topic': inactive; 42 days .*; held by 'STATE.md:3'")
        self.assertIn("'example/recent-work': active;", out.stdout)
        self.assertIn("Mark 'example/retire-me'", out.stdout)

    def project_fixture(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        lanes = self.root / 'lanes'
        lanes.mkdir()
        self.config.write_text('# Coordination\n## Repositories\n| Repo | Checkout |\n|---|---|\n'
                               '| `example/signal` | checkout |\n| `example/catalog` | checkout |\n')
        self.declare('botany', 'lighthouse')
        for i in range(1, 101):
            scope = f'# Scope\nW{i} — `example/signal`: work\n' if i % 2 else 'Project: signal\n'
            (lanes / f'{i}-signal-change-{i}.md').write_text(scope)
        (lanes / '201-catalog-backfill.md').write_text('Host: staging: example/catalog\n')
        (lanes / '201-launch.json').write_text('{"project":"catalog"}')
        (lanes / '202-catalog-cleanup.md').write_text('Project: catalog\n')
        (lanes / '203-launch.json').write_text('{"lane":{"project":"catalog"}}')
        (lanes / '301-botany-feature.md').write_text('Scope: example/botany\n')
        (lanes / '401-lighting-fix.md').write_text('Project: lighthouse\n')
        (lanes / '501-signal-lookalike.md').write_text('# Goal\nNo project metadata.\n')
        (lanes / '502-no-metadata.md').write_text('Host: staging: selected for review\n')
        self.state.write_text('# State\n## Plans in flight\n'
                              '| Improve lighting | plan.md | O2 | — | W401 | follow-up |\n'
                              '## Closed lanes\n| W2 | Finished change | Closed | none | Manual |\n')
        ledger = self.root / 'OPEN-ITEMS.json'
        item = dict(id='botany-review', kind='pr', subject={'repo': 'example/botany', 'number': 9,
                    'head': 'a' * 40}, actor='owner', action='review')
        ledger.write_text(json.dumps(dict(version=1, items=[item])))
        self.commit('2026-10-01')
        # Keep W202's identity after the prompt is removed. Deduplicate W201's record and prompt.
        (lanes / '202-catalog-cleanup.md').unlink()
        self.commit('2026-11-03')
        # These three projects remain active for different reasons. The report has no metadata.
        report = self.root / 'reports/100-bundle/trace.txt'
        report.parent.mkdir()
        report.write_text('New report evidence, without a project field.\n')
        item['action'] = 'review after updates'
        ledger.write_text(json.dumps(dict(version=1, items=[item])))
        self.state.write_text(self.state.read_text().replace('follow-up', 'next check'))
        self.commit('2026-12-12')

    def test_project_activity_groups_many_old_lanes_and_reports_unattributed_once(self):
        self.project_fixture()
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        projects = out.stdout.split('Declared projects:')[1].split('Closed STATE rows:')[0]
        self.assertRegex(projects, r"'example/catalog': inactive; 75 days .* source '[a-f0-9]+:lanes/203-launch.json'; 3 lanes; candidate")
        self.assertEqual(projects.count('unattributed:'), 1)
        self.assertIn("unattributed: 2 (examples: 'lanes/501-signal-lookalike.md', 'lanes/502-no-metadata.md')", projects)
        for key in ('example/signal', 'example/botany', 'example/lighthouse'):
            self.assertIn(f"'{key}': active;", projects)
            self.assertNotIn(f"Mark '{key}", out.stdout)
        for key in ('improve-lighting', 'signal-change-1'):
            self.assertNotIn(f"'{key}':", projects)
        self.assertEqual(out.stdout.count("Mark 'example/catalog'"), 1)
        self.assertIn("Archive STATE.md:5 ('W2')", out.stdout)
        out = self.audit('--references-reviewed', '--pin', 'W203', 'active lookup')
        self.assertRegex(out.stdout, r"'example/catalog': .* 3 lanes; held by 'active lookup'")
        self.assertNotIn("Mark 'example/catalog'", out.stdout)

    def record_fixture(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        lanes, reports = self.root / 'lanes', self.root / 'reports'
        lanes.mkdir()
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        self.config.write_text('## Repositories\n| Repo | Checkout |\n|---|---|\n'
                               '| `example/atlas` (Atlas Launch), ours | checkout |\n'
                               '| example/beacon (Beacon Archive), example/cinder, external | checkout |\n')
        state = ['# State', '## Closed lanes', '| Lane | Description | State | Next | Launch |']
        for i in range(1, 451):
            if i <= 400:
                title, prs = 'Queue: refresh evidence', f'example/atlas#{i}'
            elif i <= 430:
                title = 'Queue: close experiment' if i <= 420 else 'Beacon Archive: close experiment'
                prs = f'example/beacon#{i}' if i <= 420 else ''
                if i > 420:
                    state.append(f'| W{i} | Routine change | Closed | none | `beacon-archive-{i}` |')
            else:
                title, prs = 'Operations: routine change', ''
                # A launch task can differ from the coordinator lane number.
                launch = f'`atlas-launch-{i + 1000}`; [receipt](lanes/{i}-launch.json)'
                state.append(f'| W{i} | Routine change | Closed | none | {launch} |')
            header = f'lane: W{i}\ntitle: "{title}"\nstate: closed\nprs: {prs}\n'
            (lanes / f'W{i}.record.md').write_text(f'---\n{header}---\n\nRecord body.\n' if i % 2 else header + '\nRecord body.\n')
            (lanes / f'W{i}-ticket-{i}.md').write_text('# Goal\nA prompt with no project field.\n')
            (reports / f'W{i}-REPORT.md').write_text('Report with no project field.\n')
        # A declared repo does not teach a new alias from a same-lane task.
        state += ['| W400 | Routine change | Closed | none | `atlas-worker-1400` |',
                  '| W451 | Routine change | Closed | none | `atlas-worker-1451` |',
                  '| beacon-452 | Routine change | Closed | none | Manual |',
                  '## Retired topics', '| Topic | Note |', '| example/delta | archived |',
                  '## Plans in flight', '| Plan | Note |', '| example/ember | paused |']
        self.state.write_text('\n'.join(state) + '\n')
        (lanes / 'W451-worker-task.md').write_text('No repository here.\n')
        (lanes / 'W452-ticket-452.md').write_text('Inherited from the STATE task ID.\n')
        (lanes / 'W453-path-lookalike.md').write_text('# Scope\n`docs/readme.md`\n')
        (reports / 'W453-REPORT.md').write_text('No repository here either.\n')
        (lanes / 'W454.record.md').write_text('lane: W454\ntitle: Ideas: plan this\nprs: stranger/beacon#10\n')
        (lanes / 'W455.record.md').write_text('lane: W455\ntitle: Atlas Launch: title only\nstate: closed\n')
        (lanes / 'W456.record.md').write_text('lane: W456\ntitle: Ideas: unrelated title\nstate: closed\n')
        self.commit('2026-11-03')
        # Only a report changes; even its lane has no PR and uses the STATE launch alias.
        (reports / 'W450-REPORT.md').write_text('Substantive follow-up report.\n')
        self.commit('2026-12-12')

    def test_record_front_matter_and_state_task_ids_attribute_numbered_files(self):
        self.record_fixture()
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        projects = out.stdout.split('Declared projects:')[1].split('Closed STATE rows:')[0]
        self.assertIn("unattributed: 8 (examples: 'STATE.md W400', 'STATE.md W451', 'lanes/W451-worker-task.md')", projects)
        self.assertEqual(projects.count('unattributed:'), 1)
        self.assertRegex(projects, r"'example/beacon': inactive; 42 days .*; 31 lanes; candidate")
        self.assertRegex(projects, r"'example/atlas': active; 3 days .*:reports/W450-REPORT.md'; 420 lanes\n")
        self.assertIn("'example/cinder': not checked (no dated evidence)", projects)
        for repo in ('example/delta', 'example/ember'):
            self.assertRegex(projects, rf"'{repo}': inactive; 42 days .*; 0 lanes; held by ")
        self.assertEqual(sum(line.startswith('- ') for line in projects.splitlines()), 5)
        self.assertNotIn('ambiguous', projects)
        marks = [line for line in out.stdout.splitlines() if line.startswith('  - Mark ')]
        self.assertEqual(len(marks), 1, projects)
        self.assertIn("Mark 'example/beacon'", marks[0])
        self.assertIn("('W452') to STATE-archive.md", out.stdout)
        out = self.audit('--references-reviewed', '--inactive-days', '2')
        self.assertRegex(out.stdout, r"'example/atlas': inactive; 3 days .*:reports/W450-REPORT.md'; 420 lanes; candidate")
        for pin in ('beacon', '#401', 'W452'):
            with self.subTest(pin=pin):
                out = self.audit('--references-reviewed', '--pin', pin, 'active lookup')
                self.assertRegex(out.stdout, r"'example/beacon': .*; 31 lanes; held by 'active lookup'")

    def test_no_repository_table_cannot_nominate_even_a_manual_topic(self):
        self.state.write_text('# State\n## Retired topics\n| example/tools | prior work |\n')
        (self.root / 'coordination.json').write_text('{"repos":["example/tools"]}')
        self.config.write_text('# Coordination\n## Repositories\nNo table.\n')
        out = self.audit('--references-reviewed', '--topic', 'example/tools', '2026-10-01', 'note')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('not checked (no declared repositories)', out.stdout)
        self.assertIn("unattributed: 1 (examples: '--topic example/tools')", out.stdout)
        self.assertNotIn('Mark ', out.stdout)

    def test_declared_alias_mentions_date_state_and_ledger_activity(self):
        self.declare('example/marker (Search UI)', 'example/cobalt (Indexer)', 'example/amber')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n## Retired topics\n- Search UI — archived\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        (lanes / 'W1.record.md').write_text('lane: W1\ntask_id: search-ui-601\nprs:\n - example/cobalt#7\n')
        (lanes / 'W2.record.md').write_text('lane: W2\nprs: example/amber#23\n')
        ledger = self.root / 'OPEN-ITEMS.json'
        ledger.write_text('{"version":2,"items":[]}')
        self.commit('2026-10-01')
        self.state.write_text(self.state.read_text() + '## Decisions in force\n- Keep Search UI available.\n')
        self.commit('2026-12-11')
        item = dict(id='follow-up', kind='owner', actor='owner', action='Confirm Indexer is ready',
                    subject={'key': 'review', 'wait': 'decision', 'evidence': 'Not another-owner/amber.'})
        ledger.write_text(json.dumps(dict(version=2, items=[item])))
        self.commit('2026-12-12')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertRegex(out.stdout, r"'example/marker': active; 4 days .*STATE.md:5'; 1 lane")
        self.assertRegex(out.stdout, r"'example/cobalt': active; 3 days .*OPEN-ITEMS.json:follow-up'; 1 lane")
        self.assertIn("'example/amber': inactive; 75 days", out.stdout)

    def test_explicit_foreign_artifact_never_inherits_declared_activity(self):
        self.declare('tools')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        (lanes / 'W1-work.md').write_text('Project: tools\n')
        record = lanes / 'W1.record.md'
        record.write_text('lane: W1\nprs: example/tools#7\n')
        self.commit('2026-10-01')
        record.write_text('lane: W1\nprs: stranger/tools#8\n')
        (self.root / 'reports/W1-REPORT.md').write_text('Repo: stranger/tools\n')
        self.commit('2026-12-12')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("unattributed: 2 (examples: 'lanes/W1.record.md', 'reports/W1-REPORT.md')", out.stdout)
        self.assertRegex(out.stdout, r"'example/tools': inactive; 75 days .*; 1 lane; candidate")

    def test_unused_record_title_does_not_attribute_untyped_ledger_history(self):
        self.declare('tools')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        (lanes / 'W1.record.md').write_text('lane: W1\ntitle: Migration: refresh evidence\nprs: example/tools#9\n')
        ledger = self.root / 'OPEN-ITEMS.json'
        item = dict(id='migration-review', kind='owner', topic='migration', actor='owner', action='review',
                    subject={'key': 'review', 'wait': 'decision', 'evidence': 'Decide whether to continue'})
        ledger.write_text(json.dumps(dict(version=2, items=[item])))
        self.commit('2026-10-01')
        ledger.write_text('{"version":2,"items":[]}')
        self.commit('2026-11-03')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("unattributed: 1 (examples: 'OPEN-ITEMS.json:migration-review')", out.stdout)
        self.assertIn("Mark 'example/tools'", out.stdout)
        self.assertNotIn("Mark 'migration'", out.stdout)

    def test_bulk_cleanup_keeps_deleted_lanes_at_their_last_work_date(self):
        self.declare('library')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        for i in range(1, 468):
            (lanes / f'W{i}.record.md').write_text(f'lane: W{i}\nprs: example/library#{i}\n')
            (lanes / f'W{i}-prompt.md').write_text(f'Work for lane {i}.\n')
        report = self.root / 'reports/W1-REPORT.md'
        report.write_text('Initial report.\n')
        self.commit('2026-10-01')
        report.write_text('Last substantive result.\n')
        self.commit('2026-11-10')
        last_work = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=self.root, text=True).strip()
        for path in sorted(lanes.iterdir())[:787]:
            path.unlink()
        self.commit('2026-12-15')
        for path in lanes.iterdir():
            path.unlink()
        report.unlink()
        self.commit('2026-12-15')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("'example/library': inactive; 35 days since substantive work; last activity 2026-11-10; "
                      f"source '{last_work}:reports/W1-REPORT.md'; 467 lanes; candidate", out.stdout)
        self.assertNotIn('^:lanes/', out.stdout)

    def test_exact_moves_do_not_reset_activity_but_edited_moves_do(self):
        self.declare('ledger', 'canvas')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        lanes, reports, archive = (self.root / name for name in ('lanes', 'reports', 'archive'))
        lanes.mkdir()
        archive.mkdir()
        (lanes / 'W1-prompt.md').write_text('Project: ledger\nDate: 2026-11-06\n')
        (reports / 'W1-REPORT.md').write_text('Completed work for the ledger.\n')
        (archive / 'W2-prompt.md').write_text('Project: ledger\nRestored unchanged.\n')
        (lanes / 'W3-prompt.md').write_text('Project: canvas\nDraft.\n')
        subprocess.run(['git', 'add', 'archive'], cwd=self.root, check=True)
        self.commit('2026-11-03')
        (lanes / 'W1-prompt.md').rename(lanes / 'W1-renamed.md')
        (reports / 'W1-REPORT.md').rename(archive / 'W1-REPORT.md')
        (archive / 'W2-prompt.md').rename(lanes / 'W2-restored.md')
        (lanes / 'W3-prompt.md').unlink()
        (lanes / 'W3-edited.md').write_text('Project: canvas\nNew recommendation with supporting evidence.\n')
        subprocess.run(['git', 'add', '-A', 'archive'], cwd=self.root, check=True)
        self.commit('2026-12-15')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertRegex(out.stdout, r"'example/ledger': inactive; 39 days .*2026-11-06; source '[^']+'; 2 lanes; candidate")
        self.assertRegex(out.stdout, r"'example/canvas': active; 0 days .*:lanes/W3-edited.md'; 1 lane")

    def test_colliding_repo_names_do_not_merge_and_ambiguous_lanes_are_not_nominated(self):
        self.state.write_text('# State\n')
        self.config.write_text('## Repositories\n| `one/atlas` | checkout |\n| `two/atlas` | checkout |\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        (lanes / '1-task.md').write_text('Repo: one/atlas\nDate: 2026-10-01\n')
        (lanes / '2-task.md').write_text('Repo: two/atlas\nDate: 2026-12-10\n')
        out = self.audit('--references-reviewed')
        self.assertRegex(out.stdout, r"'one/atlas': .* 1 lane; candidate")
        self.assertIn("'two/atlas': active; 5 days", out.stdout)
        (lanes / '3-task.md').write_text('Project: atlas\nDate: 2026-11-01\n')
        out = self.audit('--references-reviewed', '--topic', 'atlas', '2026-10-01', 'note')
        self.assertIn("unattributed: 2 (examples: '--topic atlas (ambiguous; use owner/repo)', 'lanes/3-task.md')", out.stdout)
        self.assertIn("'one/atlas': not checked (ambiguous project evidence", out.stdout)
        self.assertNotIn('Mark ', out.stdout)

    def test_removed_ledger_rows_date_all_typed_references(self):
        self.declare('fern', 'cedar', 'spruce', 'elm', 'orchard')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        for number, project in enumerate(('fern', 'cedar', 'spruce', 'elm'), 1):
            (lanes / f'{number}-prompt.md').write_text(f'Project: {project}\n')
        ledger = self.root / 'OPEN-ITEMS.json'
        empty = '{"version":2,"items":[]}'
        ledger.write_text(empty)
        self.commit('2026-10-01')
        dependency = dict(waiting={'kind': 'task', 'task': {'project': 'orchard', 'number': 5}}, requires=[
            dict(kind='accepted_task_outcome', task={'project': 'fern', 'number': 1}),
            dict(kind='delivered_gate', task={'project': 'cedar', 'number': 2}, card_hash='a' * 64),
            dict(kind='merged_pr', repo='example/elm', number=7),
        ])
        pull = dict(repo='example/orchard', number=8, head='a' * 40,
                    after_merge={'task': {'project': 'spruce', 'number': 3}, 'actor': 'owner', 'action': 'try'})
        ledger.write_text(json.dumps(dict(version=2, items=[
            dict(id='wait', kind='dependency', subject=dependency, actor='owner', action='recheck'),
            dict(id='merge', kind='pr', subject=pull, actor='owner', action='review'),
        ])))
        self.commit('2026-12-01')
        ledger.write_text(empty)
        self.commit('2026-12-12')
        out = self.audit('--references-reviewed')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotIn('Mark ', out.stdout)
        out = self.audit('--references-reviewed', '--inactive-days', '2')
        for project, item in (('fern', 'wait'), ('cedar', 'wait'), ('elm', 'wait'), ('spruce', 'merge')):
            self.assertRegex(out.stdout, rf"'example/{project}': inactive; 3 days .* source '[a-f0-9]+\^:OPEN-ITEMS.json:{item}'; 1 lane; candidate")

    def test_first_parent_merge_dates_reports_when_they_reach_the_coordinator(self):
        self.declare('garden')
        subprocess.run(['git', 'init', '-q', '--initial-branch=fixture'], cwd=self.root, check=True)
        self.state.write_text('# State\n')
        (self.root / 'lanes').mkdir()
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        (self.root / 'lanes/1-prompt.md').write_text('Repo: example/garden\n')
        self.commit('2026-10-01')
        subprocess.run(['git', 'switch', '-qc', 'side'], cwd=self.root, check=True, capture_output=True)
        (self.root / 'reports/1-REPORT.md').write_text('Work recorded on the side branch.\n')
        self.commit('2026-10-02')
        subprocess.run(['git', 'switch', '-q', 'fixture'], cwd=self.root, check=True, capture_output=True)
        env = dict(os.environ, GIT_AUTHOR_DATE='2026-12-12T12:00:00Z', GIT_COMMITTER_DATE='2026-12-12T12:00:00Z')
        subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        'merge', '--no-ff', '-qm', 'Bring in report', 'side'],
                       cwd=self.root, env=env, check=True, capture_output=True)
        out = self.audit('--references-reviewed')
        self.assertNotIn("Mark 'example/garden'", out.stdout)
        out = self.audit('--references-reviewed', '--inactive-days', '2')
        self.assertRegex(out.stdout, r"'example/garden': inactive; 3 days .* source '[a-f0-9]+:reports/1-REPORT.md'; 1 lane; candidate")

    def test_history_scope_and_incomplete_history(self):
        self.declare('alpha', 'manual')
        subprocess.run(['git', 'init', '-q', str(self.root.parent)], check=True)
        (self.root / 'lanes').mkdir()
        (self.root / 'OPEN-ITEMS.json').write_text('{"version":1,"items":[]}')
        self.state.write_text('# STATE\n')
        (self.root / 'lanes/X4-alpha.md').write_text('# Scope\nX4 — `example/alpha`.\n')
        (self.root / 'coordination.json').write_text('{"lane_prefix":"X"}')
        self.commit('2026-10-01')
        out = self.audit('--references-reviewed')
        self.assertRegex(out.stdout, r"'example/alpha': inactive; 75 days .* source '[a-f0-9]+:coord/lanes/X4-alpha.md'; 1 lane; candidate")
        for limit, reason in (('MAX_HISTORY_PATH_BYTES', 'Git path history size limit reached'),
                              ('MAX_HISTORY_BYTES', 'Git activity history size limit reached'),
                              ('HISTORY_SECONDS', 'Git history time limit reached')):
            with self.subTest(limit=limit):
                out = self.audit('--references-reviewed', '--topic', 'manual', '2026-10-01', 'note',
                                 patch=f'retirement.{limit} = 0')
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertIn(f'Automatic projects: not checked ({reason!r})', out.stdout)
                self.assertNotIn("Mark 'example/alpha'", out.stdout)
                self.assertIn("Mark 'example/manual'", out.stdout)
        worktree = self.root.parent / 'linked'
        subprocess.run(['git', 'worktree', 'add', '-q', '--detach', str(worktree)],
                       cwd=self.root, check=True, capture_output=True)
        linked = worktree / 'coord'
        (linked / 'reports').mkdir()
        (linked / 'COORDINATION.md').write_text(self.config.read_text() + 'Lane prefix: X\n')
        out = self.audit('--references-reviewed', root=linked)
        self.assertRegex(out.stdout, r"'example/alpha': .*candidate")

    def test_topic_alias_protection_even_on_manual_override(self):
        self.declare('same-work')
        self.state.write_text('# STATE\n## Open lanes\n| W8 | Different title | Active | work | Manual |\n')
        (self.root / 'reports/8-REPORT.md').write_text('Project: same-work\nDate: 2026-10-01\n')
        opts = ('--references-reviewed', '--topic', 'Same-Work', '2026-01-01', 'pointer')
        out = self.audit(*opts)
        self.assertRegex(out.stdout, r"'example/same-work': .*held by 'STATE.md:3'")
        out = self.audit(*opts, patch='def fail(*args):\n    raise ValueError("shallow")\nretirement.git_history = fail')
        self.assertIn('Automatic projects: not checked', out.stdout)
        self.assertRegex(out.stdout, r"'example/same-work': .*held by 'STATE.md:3'")

    def test_inventory_thresholds_order_exact_list_and_no_writes(self):
        self.declare('idle', 'recent')
        self.artifact('8-REPORT.md', 30_000_000)
        self.artifact('8-evidence.json', 30_000_000)
        self.artifact('group/clip', 55_000_000)
        self.artifact('limit', 50_000_000)
        before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')}
        out = self.audit('--references-reviewed', '--topic', 'idle', '2026-09-16', 'old.md:8',
                         '--topic', 'recent', '2026-09-17', 'work.md:3', '--inactive-days', '89')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertLess(out.stdout.index("'W8'"), out.stdout.index("'reports/group'"))
        self.assertIn("'example/idle': inactive; 90 days", out.stdout)
        self.assertIn("'example/recent': active; 89 days", out.stdout)
        self.assertNotIn('reports/limit', out.stdout)
        self.assertIn('Archive STATE.md:3', out.stdout)
        path = self.root / 'reports/8-evidence.json'
        s = path.stat()
        digest = hashlib.sha256(json.dumps((s.st_dev, s.st_ino, s.st_mode, s.st_size,
                                            s.st_mtime_ns, s.st_ctime_ns)).encode()).hexdigest()
        self.assertIn(f"'reports/8-evidence.json': 30000000 bytes, stat-sha256={digest}", out.stdout)
        self.assertEqual(before, {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in self.root.rglob('*')})

    def test_direct_typed_parked_and_indirect_pins(self):
        self.declare('example/repo (held)', 'done')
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
        self.assertIn('none found (no candidates)', out.stdout)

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
        self.assertIn('reconcile live and indirect references, then rerun the same retirement-audit command with --references-reviewed.', out.stdout)
        self.assertIn('none found', out.stdout)
        self.assertNotIn('Exact-list approval checklist', out.stdout)
        ledger = self.root / 'OPEN-ITEMS.json'
        self.config.write_text('Open items: ledger\n')
        for contents, reason in ((None, 'missing'), ('{', 'Expecting')):
            if contents:
                ledger.write_text(contents)
            out = self.audit('--references-reviewed')
            self.assertEqual(out.returncode, 1)
            self.assertIn(reason, out.stdout)
            self.assertIn('not checked', out.stdout)
            self.assertIn('correct the scan error above', out.stdout)
            self.assertIn('rerun the same retirement-audit command with --references-reviewed', out.stdout)
            self.assertNotIn('Exact-list approval checklist', out.stdout)

    def test_unknown_entries_only_hold_affected_groups(self):
        self.artifact('clean/clip', 61_000_000)
        self.artifact('linked/clip', 62_000_000)
        self.artifact('7-REPORT.md', 63_000_000)
        self.artifact('private/locked-file', 64_000_000)
        self.artifact('incomplete/small', 100, '2026-01-01')
        reports = self.root / 'reports'
        (reports / 'linked/dead').symlink_to('missing')
        (reports / 'W7-old-link.md').symlink_to('missing')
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
            ('W7-old-link.md', 'symlink', 'W7'),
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
        self.declare('old')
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
        view = out.stdout.split('Old small groups')[1].split('Declared projects:')[0]
        self.assertIn('showing 20 of 23', view)
        self.assertIn("'W8': 50000000 bytes across 2 files under reports/; newest file 90 days old; advisory only", view)
        self.assertIn("'reports/old': 20000000 bytes across 1 files under reports/; newest file 348 days old; held by 'live lookup'", view)
        self.assertLess(view.index("'W8'"), view.index("'reports/old'"))
        self.assertLess(view.index('small-20.md'), view.index('small-03.md'))
        self.assertNotIn('small-02.md', view)
        self.assertNotIn('reports/mixed', out.stdout)
        self.assertIn("'example/old': inactive; 90 days since substantive work; last activity 2026-09-16; source 'topic.md'; 0 lanes; held by 'live lookup'", out.stdout)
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
