"""coordinator.py: the drift audit on two sample folders, the routines and `now`."""
import datetime as dt
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE.parents[1] / 'skills/lane-coordinator/scripts/coordinator.py'
FIXTURES = HERE / 'fixtures/coordinators'
TODAY = '2026-11-28'
GIT_ENV = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
GIT_ENV.update(GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid',
               GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid')


def dated_git_env(date='2026-10-01T12:00:00Z'):
    return {**GIT_ENV, 'GIT_AUTHOR_DATE': date, 'GIT_COMMITTER_DATE': date}


# A fake `lane`/`gh`: answers from a JSON map of argv to {out, exit}; logs every call.
FAKE = '''#!/usr/bin/env python3
import json, os, pathlib, sys
args = [pathlib.Path(sys.argv[0]).name, *sys.argv[1:]]
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
rows = json.loads(pathlib.Path(os.environ['FAKE_RESPONSES']).read_text())
row = rows.get(' '.join(args[:3]))
if row is None:
    sys.stderr.write('unexpected call')
    sys.exit(9)
sys.stdout.write(row['out'])
sys.stderr.write(row.get('err', ''))
sys.exit(row.get('exit', 0))
'''


def load_script(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(FIXTURES, self.tmp / 'coordinators')
        self.dir = self.tmp / 'coordinators'
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        for name in ('lane', 'gh'):
            (self.bin / name).write_text(FAKE)
            (self.bin / name).chmod(0o755)
        self.log, self.responses = self.tmp / 'log.jsonl', self.tmp / 'responses.json'
        self.respond({})

    def respond(self, rows):
        self.responses.write_text(json.dumps(rows))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def run_script(self, *args, env_extra=None, cwd=None):
        env = {**os.environ, 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
               'FAKE_LOG': str(self.log), 'FAKE_RESPONSES': str(self.responses), **(env_extra or {})}
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                              env=env, cwd=cwd or self.dir, timeout=120, check=False)

    def audit(self, *roots, extra=(), env_extra=None):
        args = ['audit', '--fleet', 'fleet.md', '--today', TODAY, '--json']
        for root in roots:
            args += ['--root', root]
        result = self.run_script(*args, *extra, env_extra=env_extra)
        return result.returncode, json.loads(result.stdout)


class AuditTests(Base):
    def test_clean_folder_has_no_rows(self):
        code, doc = self.audit('clean-local')
        self.assertEqual((code, doc['rows']), (0, []))

    def test_audit_requires_the_plans_section_heading(self):
        state = self.dir / 'clean-local/STATE.md'
        original = state.read_text()
        for replacement in ('Plans in flight', '## Plans in flight archive'):
            with self.subTest(replacement=replacement):
                state.write_text(original.replace('## Plans in flight (required)', replacement))
                code, doc = self.audit('clean-local')
                self.assertEqual(code, 1)
                [row] = doc['rows']
                self.assertEqual(row['check'], 'state-shape')
                self.assertEqual(row['detail'], 'missing sections: Plans in flight')

    def test_audit_accepts_plans_heading_without_required_label(self):
        state = self.dir / 'clean-local/STATE.md'
        state.write_text(state.read_text().replace('## Plans in flight (required)', '## Plans in flight'))
        code, doc = self.audit('clean-local')
        self.assertEqual((code, doc['rows']), (0, []))

    def test_audit_reads_canonical_legacy_and_mixed_archive_history(self):
        root = self.dir / 'clean-local'
        for names in (('STATE-archive.md',), ('CLOSED-2026-11.md',),
                      ('STATE-archive.md', 'CLOSED-2026-11.md')):
            with self.subTest(names=names):
                for path in root.glob('STATE-archive.md'):
                    path.unlink()
                for path in root.glob('CLOSED-*.md'):
                    path.unlink()
                for index, name in enumerate(names, 1):
                    (root / name).write_text(f'| W{index} | archived |\n')
                code, doc = self.audit('clean-local')
                self.assertEqual((code, doc['rows']), (0, []))

    def test_audit_reports_unreadable_archive_history(self):
        for name in ('STATE-archive.md', 'CLOSED-2026-11.md'):
            with self.subTest(name=name):
                for path in self.dir.glob('clean-local/*archive.md'):
                    path.unlink()
                for path in self.dir.glob('clean-local/CLOSED-*.md'):
                    path.unlink()
                (self.dir / 'clean-local' / name).write_bytes(b'\xff')
                code, doc = self.audit('clean-local')
                self.assertEqual(code, 2)
                self.assertTrue(any(row['check'] == 'archive' for row in doc['rows']), doc['rows'])

    def test_audit_rejects_new_writes_to_legacy_monthly_archives(self):
        state = self.dir / 'clean-local/STATE.md'
        original = state.read_text()
        for instruction, filename in (('append its row to', 'CLOSED-2026-11.md'),
                                      ('fold its row into', 'CLOSED-YYYY-MM.md')):
            with self.subTest(filename=filename):
                state.write_text(original + f'\n- When a lane closes, {instruction} `{filename}`.\n')
                code, doc = self.audit('clean-local')
                row = next(item for item in doc['rows'] if item['check'] == 'archive-write')
                self.assertEqual(code, 1)
                self.assertIn('STATE-archive.md', row['detail'])
                self.assertIn(filename, row['detail'])

    def test_audit_accepts_read_only_legacy_archive_references(self):
        state = self.dir / 'clean-local/STATE.md'
        original = state.read_text()
        for instruction in (
                'Existing `CLOSED-*.md` files are read-only legacy history.',
                'Never store new rows in `CLOSED-2026-11.md`.',
                'Do not save or put new rows in `CLOSED-2026-11.md`.'):
            with self.subTest(instruction=instruction):
                state.write_text(original + f'\n- {instruction}\n')
                code, doc = self.audit('clean-local')
                self.assertEqual((code, doc['rows']), (0, []))

    def test_archive_read_only_clause_does_not_exempt_another_write_on_same_line(self):
        state = self.dir / 'clean-local/STATE.md'
        state.write_text(state.read_text() +
                         '\n- Read CLOSED-2026-10.md as legacy history; append new rows to `CLOSED-2026-11.md`.\n')
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 1)
        row = next(item for item in doc['rows'] if item['check'] == 'archive-write')
        self.assertIn('CLOSED-2026-11.md', row['detail'])

    def test_audit_accepts_copying_legacy_history_into_canonical_archive(self):
        state = self.dir / 'clean-local/STATE.md'
        state.write_text(state.read_text() +
                         '\n- Copy existing rows from `CLOSED-2026-11.md` to `STATE-archive.md`.\n')
        code, doc = self.audit('clean-local')
        self.assertEqual((code, doc['rows']), (0, []))

    def test_drifted_folder_is_flagged_with_file_line_rows(self):
        code, doc = self.audit('clean-local', 'drifted-local')
        self.assertEqual(code, 1)
        rows = {(row['check'], f"{row['file']}:{row['line']}") for row in doc['rows']}
        self.assertEqual(rows, {
            ('pointer', 'drifted-local/AGENTS.md:1'),
            ('copy', 'drifted-local/AGENTS.md:5'),
            ('temp-rule', 'drifted-local/AGENTS.md:6'),
            ('stale-fact', 'drifted-local/STATE.md:15'),
            ('state-shape', 'drifted-local/STATE.md:1'),
            ('state-budget', 'drifted-local/STATE.md:1'),
            ('launch-line', 'drifted-local/STATE.md:26'),
            ('prompt-shape', 'drifted-local/lanes/W13-docs.md:1'),
            ('friction-age', 'drifted-local/reports/SKILL-FRICTION.md:3'),
            ('friction-format', 'drifted-local/reports/SKILL-FRICTION.md:3'),
        })
        self.assertTrue(all(row['owner'] == 'drifted-coord' for row in doc['rows']))
        launch = next(row for row in doc['rows'] if row['check'] == 'launch-line')['detail']
        for problem in ('no `--creation-id`', '`--label docs`', '`--by other-coord` is not `drifted-coord`'):
            self.assertIn(problem, launch)
        self.assertEqual(self.calls(), [], 'audit without --lane-review-repo makes no network calls')

    def test_text_table_names_file_line_and_owner(self):
        result = self.run_script('audit', '--root', 'drifted-local', '--fleet', 'fleet.md', '--today', TODAY)
        self.assertEqual(result.returncode, 1)
        self.assertIn('| `drifted-local/STATE.md:15` | stale-fact | drifted-coord |', result.stdout)

    def test_well_formed_launch_for_the_wrong_project(self):
        coordination = self.dir / 'clean-local/COORDINATION.md'
        coordination.write_text(coordination.read_text().replace('--by <project>-coord', '--by drifted-coord')
                                .replace('--label W<n>', '--label F12'))
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 1)
        [row] = doc['rows']
        self.assertEqual(row['check'], 'launch-line')
        self.assertIn('`--by drifted-coord` is not `clean-coord`', row['detail'])
        self.assertIn('(W<n>)', row['detail'])

    def test_overlay_budget_is_lower_only(self):
        state = self.dir / 'clean-local/STATE.md'
        state.write_text(state.read_text() + 'word ' * 1100)
        code, doc = self.audit('clean-local')
        self.assertEqual([row['detail'] for row in doc['rows']], [f'{len(state.read_text().split())}/1200 words'])

    def test_repeat_rows_from_previous_week(self):
        first = self.tmp / 'week1.json'
        self.run_script('audit', '--root', 'drifted-local', '--fleet', 'fleet.md', '--today', TODAY,
                        '--json-out', str(first))
        # The STATE grows and lines move; the same findings are still repeats.
        state = self.dir / 'drifted-local/STATE.md'
        state.write_text('\n\n' + state.read_text() + ' more' * 50)
        code, doc = self.audit('drifted-local', extra=('--previous', str(first)))
        repeats = {row['check']: row['repeat'] for row in doc['rows']}
        self.assertTrue(repeats['stale-fact'] and repeats['launch-line'] and repeats['state-budget'])
        new = self.dir / 'drifted-local/AGENTS.md'
        new.write_text(new.read_text() + '- Hosts: old-user runs the lanes.\n')
        code, doc = self.audit('drifted-local', extra=('--previous', str(first)))
        fresh = [row for row in doc['rows'] if not row['repeat']]
        self.assertEqual([(row['check'], row['line']) for row in fresh], [('stale-fact', 7)])

    def test_history_lines_and_old_prompts_are_skipped(self):
        state = self.dir / 'clean-local/STATE.md'
        state.write_text(state.read_text() + '\n- old-box was retired on 11-01.\n')
        old = self.dir / 'clean-local/lanes/W2-old.md'
        old.write_text('# Goal\nold\n')
        stamp = dt.datetime(2026, 10, 1, tzinfo=dt.timezone.utc).timestamp()
        os.utime(old, (stamp, stamp))
        self.assertEqual(self.audit('clean-local'), (0, {'version': 1, 'date': TODAY,
                                                          'notes': [], 'rows': []}))

    def test_prompt_shape_ignores_lane_inputs_but_checks_prompts(self):
        lanes = self.dir / 'clean-local/lanes'
        stamp = dt.datetime(2026, 11, 28, 12, tzinfo=dt.timezone.utc).timestamp()
        for name in ('W-input-brief.md', 'W-input-12-brief.md', 'W12-input-validation.md'):
            path = lanes / name
            path.write_text('# Brief\n')
            os.utime(path, (stamp, stamp))
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 1)
        self.assertEqual([(row['file'], row['check']) for row in doc['rows']],
                         [('clean-local/lanes/W12-input-validation.md', 'prompt-shape')])

    def test_prompt_age_uses_git_history_for_clean_files_and_can_widen(self):
        root = self.dir / 'clean-local'
        prompt = root / 'lanes/W12-fix.md'
        prompt.write_text('# not one of the required headings\n')
        subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'add', '.'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'old prompt'], cwd=root,
                       env=dated_git_env(), check=True)
        stamp = dt.datetime(2026, 11, 28, 12, tzinfo=dt.timezone.utc).timestamp()
        os.utime(prompt, (stamp, stamp))
        self.assertEqual(self.audit('clean-local'), (0, {'version': 1, 'date': TODAY,
                                                        'notes': [], 'rows': []}))
        code, doc = self.audit('clean-local', env_extra={'GIT_DIR': str(self.tmp / 'missing-git-dir'),
                                                         'GIT_WORK_TREE': str(root)})
        self.assertEqual((code, doc['rows']), (0, []))
        code, doc = self.audit('clean-local', extra=('--prompt-days', '60'))
        self.assertEqual(code, 1)
        self.assertEqual([row['check'] for row in doc['rows']], ['prompt-shape'])

    def test_failed_prompt_git_history_is_unknown(self):
        module = load_script(SCRIPT)
        root = self.dir / 'clean-local'
        run = subprocess.run

        def git(*args, **kwargs):
            command = args[0]
            if command[:3] == ['git', '-C', str(root)]:
                return subprocess.CompletedProcess(command, 0, b'true\n', b'') if command[3] == 'rev-parse' else \
                    subprocess.CompletedProcess(command, 1, b'', b'cannot read history')
            return run(*args, **kwargs)

        with mock.patch.object(module.subprocess, 'run', side_effect=git), \
             mock.patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(module.main(['audit', '--root', str(root), '--today', TODAY]), 2)
        self.assertIn('could not determine prompt change dates', output.getvalue())

    def test_prompt_history_is_one_git_walk_for_all_paths(self):
        root = self.dir / 'clean-local'
        paths = [root / 'lanes' / name for name in ('W17-old.md', 'W18-new\nline.md', 'W19-untracked.md')]
        for path in paths:
            path.write_text('# malformed prompt\n')
        subprocess.run(['git', 'init', '-q', root], env=GIT_ENV, check=True)
        for path, date in zip(paths, ('2026-10-01T12:00:00Z', '2026-11-27T12:00:00Z')):
            subprocess.run(['git', '-C', root, 'add', path], env=GIT_ENV, check=True)
            subprocess.run(['git', '-C', root, 'commit', '-qm', 'add prompt'], env=dated_git_env(date), check=True)
        module = load_script(SCRIPT)
        with mock.patch.object(module.subprocess, 'run', wraps=subprocess.run) as run:
            dates = module.prompt_dates(root, paths, dt.date.fromisoformat(TODAY))
        self.assertEqual([date.isoformat() for date in dates.values()], ['2026-10-01', '2026-11-27', TODAY])
        self.assertEqual([call.args[0][3] for call in run.call_args_list], ['rev-parse', 'log'])
        self.assertIn('--name-only', run.call_args_list[1].args[0])

    def test_merge_dates_only_prompts_changed_against_first_parent(self):
        root = self.dir / 'clean-local'
        old, brought_in = (root / 'lanes' / name for name in ('W20-main.md', 'W21-side.md'))

        def git(*args, date='2026-10-01T12:00:00Z'):
            subprocess.run(['git', '-C', root, *args], env=dated_git_env(date), check=True)

        git('init', '-qb', 'main')
        git('commit', '-qm', 'base', '--allow-empty')
        git('branch', 'side')
        old.write_text('old mainline prompt')
        git('add', str(old))
        git('commit', '-qm', 'main prompt')
        git('checkout', '-q', 'side')
        brought_in.write_text('side prompt')
        git('add', str(brought_in))
        git('commit', '-qm', 'side prompt')
        git('checkout', '-q', 'main')
        git('merge', '-q', 'side', date='2026-11-27T12:00:00Z')

        module = load_script(SCRIPT)
        dates = module.prompt_dates(root, [old, brought_in], dt.date.fromisoformat(TODAY))
        self.assertEqual(dates, {old: dt.date(2026, 10, 1), brought_in: dt.date(2026, 11, 27)})

    def test_git_history_matches_prompt_path_literally(self):
        root = self.dir / 'clean-local'
        old = root / 'lanes/W12-x.md'
        old.write_text('# not shaped\n')
        subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'add', '.'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'old prompt'], cwd=root,
                       env=dated_git_env(), check=True)
        recent = root / 'lanes/W12-[x].md'
        recent.write_text('# malformed new prompt\n')
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 1)
        self.assertEqual([(row['file'], row['check']) for row in doc['rows']],
                         [('clean-local/lanes/W12-[x].md', 'prompt-shape')])

    def test_clean_tracked_prompt_symlink_uses_git_history(self):
        root = self.dir / 'clean-local'
        subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
        target = self.tmp / 'target-prompt.md'
        target.write_text('# malformed symlink target\n')
        link = root / 'lanes/W14-linked.md'
        link.symlink_to(os.path.relpath(target, link.parent))
        subprocess.run(['git', 'add', '.'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'old link'], cwd=root,
                       env=dated_git_env(), check=True)
        stamp = dt.datetime(2026, 11, 28, 12, tzinfo=dt.timezone.utc).timestamp()
        os.utime(target, (stamp, stamp))
        self.assertEqual(self.audit('clean-local'), (0, {'version': 1, 'date': TODAY,
                                                         'notes': [], 'rows': []}))

    def test_ignored_prompt_uses_old_git_history_instead_of_clone_mtime(self):
        root = self.dir / 'clean-local'
        prompt = root / 'lanes/W16-ignored.md'
        prompt.write_text('# previously tracked\n')
        subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'add', '.'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'track prompt'], cwd=root,
                       env=dated_git_env(), check=True)
        subprocess.run(['git', 'rm', '-q', 'lanes/W16-ignored.md'], cwd=root,
                       env=GIT_ENV, check=True)
        (root / '.gitignore').write_text('lanes/W16-ignored.md\n')
        subprocess.run(['git', 'add', '.gitignore'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'ignore prompt'], cwd=root,
                       env=dated_git_env(), check=True)
        prompt.write_text('# malformed local prompt\n')
        stamp = dt.datetime(2026, 11, 28, 12, tzinfo=dt.timezone.utc).timestamp()
        os.utime(prompt, (stamp, stamp))
        self.assertEqual(self.audit('clean-local'), (0, {'version': 1, 'date': TODAY,
                                                         'notes': [], 'rows': []}))

    def test_dangling_prompt_symlink_is_reported_without_crashing(self):
        link = self.dir / 'clean-local/lanes/W15-dangling.md'
        link.symlink_to(self.tmp / 'missing-prompt.md')
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 2)
        self.assertEqual([(row['file'], row['check'], row['detail']) for row in doc['rows']],
                         [('clean-local/lanes/W15-dangling.md', 'prompt-shape', 'unreadable prompt')])

    def test_large_prompt_window_is_a_usage_error(self):
        result = self.run_script('audit', '--root', 'clean-local', '--today', TODAY,
                                 '--prompt-days', '999999999', '--json')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('--prompt-days is too large', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_retired_names_come_only_from_fleet_and_explicit_stale(self):
        code, doc = self.audit('clean-local')
        self.assertEqual((code, doc['rows']), (0, []))
        code, doc = self.audit('clean-local', extra=('--stale', 'herdr-lane'))
        self.assertEqual(code, 1)
        self.assertEqual([row['check'] for row in doc['rows']], ['stale-fact'])

    def test_launch_line_ignores_angle_bracket_placeholders(self):
        code, doc = self.audit('clean-local')
        self.assertEqual((code, doc['rows']), (0, []))

    def test_temporary_rule_dates_roll_over_the_year(self):
        fleet = self.dir / 'date-fleet.md'
        (self.dir / 'clean-local/reports/SKILL-FRICTION.md').unlink()
        for today, deadline, overdue in (
            ('2026-12-30', '01-15', None),
            ('2027-01-02', '12-30', '2026-12-30'),
            ('2027-01-18', '01-15', '2027-01-15'),
            ('2027-03-01', '01-15', None),
            ('2024-03-02', '02-29', '2024-02-29'),
            ('2027-12-30', '02-29', None),
            ('2026-12-30', '2026-01-15', '2026-01-15'),
            ('2027-01-02', '2027-12-30', None),
        ):
            with self.subTest(today=today, deadline=deadline):
                fleet.write_text(f'Lanes stay small until {deadline}.\n')
                result = self.run_script('audit', '--root', 'clean-local', '--fleet', fleet.name,
                                         '--today', today, '--json')
                self.assertEqual(result.returncode, int(overdue is not None), result.stdout + result.stderr)
                rows = json.loads(result.stdout)['rows']
                if overdue is None:
                    self.assertEqual(rows, [])
                else:
                    [row] = rows
                    self.assertEqual(row['check'], 'temp-rule')
                    self.assertIn(f'has passed ({overdue})', row['detail'])

    def test_yearless_leap_day_resolves_to_the_next_leap_year(self):
        coordinator = load_script(SCRIPT)
        self.assertEqual(coordinator.deadline_date(None, '02', '29', dt.date(2099, 12, 30)),
                         dt.date(2104, 2, 29))
        self.assertIsNone(coordinator.deadline_date(None, '02', '30', dt.date(2027, 1, 2)))

    def test_fleet_temporary_rule_belongs_to_its_writer(self):
        code, doc = self.audit('clean-local', extra=('--today', '2026-12-20'))
        rows = [row for row in doc['rows'] if row['check'] == 'temp-rule']
        self.assertEqual([(row['file'], row['owner']) for row in rows], [('fleet/fleet.md', 'example-coord')])

    def test_lane_review_pr_age(self):
        self.respond({'gh pr list': {'out': json.dumps([
            {'number': 4, 'title': 'Weekly lane review 2026-11-16', 'createdAt': '2026-11-16T13:00:00Z',
             'url': 'https://github.com/example/knowledge/pull/4'},
            {'number': 5, 'title': 'Unrelated', 'createdAt': '2026-10-01T13:00:00Z',
             'url': 'https://github.com/example/knowledge/pull/5'}])}})
        code, doc = self.audit('clean-local', extra=('--lane-review-repo', 'example/knowledge'))
        self.assertEqual(code, 1)
        [row] = doc['rows']
        self.assertEqual((row['check'], row['file']), ('lane-review', 'https://github.com/example/knowledge/pull/4'))
        self.respond({'gh pr list': {'out': '', 'exit': 1}})
        code, doc = self.audit('drifted-local', extra=('--lane-review-repo', 'example/knowledge'))
        self.assertEqual(code, 2)
        self.assertTrue(any(row['check'] == 'stale-fact' for row in doc['rows']))
        self.assertTrue(any(row['check'] == 'lane-review' and row['detail'].startswith('unknown:')
                            for row in doc['rows']))

    def test_malformed_lane_review_item_does_not_hide_later_finding(self):
        self.respond({'gh pr list': {'out': json.dumps([
            {'title': 'lane review', 'number': 1},
            {'title': 'lane review', 'number': 2, 'createdAt': '2020-01-01T00:00:00Z',
             'url': 'https://github.com/example/project/pull/2'},
        ])}})
        code, doc = self.audit('clean-local', extra=('--lane-review-repo', 'example/project'))
        self.assertEqual(code, 2)
        details = [row['detail'] for row in doc['rows']]
        self.assertIn('unknown: invalid PR data', details)
        self.assertTrue(any('read it, then merge or close it' in detail for detail in details))

    def test_audit_malformed_project_config_is_unknown(self):
        (self.dir / 'clean-local/coordination.json').write_text('{bad json')
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 2)
        self.assertEqual([row['detail'] for row in doc['rows']], ['unreadable or invalid coordination.json'])

    def test_audit_unreadable_bundled_rule_is_unknown(self):
        module = load_script(SCRIPT)
        read = module.read
        with mock.patch.object(module, 'read', side_effect=lambda path: None if path == module.REFS / 'base-rules.md'
                               else read(path)), mock.patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(module.main(['audit', '--root', str(self.dir / 'clean-local'), '--today', TODAY]), 2)
        self.assertIn('unreadable bundled base-rules.md', output.getvalue())

    def test_audit_distinguishes_missing_overlay_from_broken_link(self):
        (self.dir / 'clean-local/AGENTS.md').unlink()
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 1)
        self.assertTrue(any('missing AGENTS.md' in row['detail'] for row in doc['rows']))
        (self.dir / 'clean-local/AGENTS.md').symlink_to('missing.md')
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 2)
        self.assertTrue(any('unreadable AGENTS.md' in row['detail'] for row in doc['rows']))

    def test_audit_failed_directory_listing_is_unknown(self):
        module = load_script(SCRIPT)
        root = self.dir / 'clean-local'
        iterdir = pathlib.Path.iterdir
        for unreadable, pattern in ((root, 'CLOSED-*.md'), (root / 'lanes', '*.md')):
            with self.subTest(unreadable=unreadable):
                def list_dir(path):
                    if path == unreadable:
                        raise PermissionError('fixture cannot list directory')
                    return iterdir(path)

                with mock.patch.object(pathlib.Path, 'iterdir', list_dir), \
                     mock.patch('sys.stdout', new_callable=io.StringIO) as output:
                    self.assertEqual(module.main(['audit', '--root', str(root), '--today', TODAY]), 2)
                self.assertIn(f'could not list {pattern}', output.getvalue())

    def test_audit_lanes_missing_is_optional_but_not_a_plain_file(self):
        lanes = self.dir / 'clean-local/lanes'
        lanes.rename(lanes.with_name('parked-prompts'))
        self.assertEqual(self.audit('clean-local')[0], 0)
        lanes.touch()
        code, doc = self.audit('clean-local')
        self.assertEqual(code, 2)
        self.assertIn('could not list *.md', [row['detail'] for row in doc['rows']])

    def test_audit_unreadable_previous_is_unknown_even_without_rows(self):
        code, doc = self.audit('clean-local', extra=('--previous', 'missing.json'))
        self.assertEqual((code, doc['rows']), (2, []))
        self.assertIn('repeats unknown', doc['notes'][0])

    def test_usage_errors(self):
        self.assertEqual(self.run_script('audit', '--root', 'missing-local').returncode, 2)
        self.assertEqual(self.run_script('audit', '--root', 'clean-local', '--root', 'drifted-local',
                                         '--owner', 'x-coord').returncode, 2)


class RoutineTests(Base):
    def brief(self, exit_code=0, **extra):
        doc = {'version': 1, 'project': 'example', 'uncertain': False,
               'counts': {'questions': 1, 'working': 2}, 'unreachable': [],
               'next_to_move': {'lane': 'example-3', 'who': 'owner', 'why': 'question'}, **extra}
        return {'out': json.dumps(doc), 'exit': exit_code}

    def run_archive_routine(self, mode):
        return self.run_script(mode, '--root', 'clean-local', '--project', 'example', '--today', TODAY,
                               env_extra={'GIT_CEILING_DIRECTORIES': str(self.dir)})

    def configure_archive_routine(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text('{"repos": ["example/project"], "me": "reader"}')
        (root / 'PEOPLE.md').write_text('# People\n')
        store = self.tmp / 'review-store'
        self.commit_review_store(store, '2026-11-28T09:00:00Z')
        self.configure_review_store(store)
        self.respond({'lane brief example': self.brief(),
                      'gh api -X': {'out': '{"total_count": 0, "items": [], "incomplete_results": false}'},
                      'gh pr list': {'out': '[]'}})
        return root

    def test_routines_accept_an_absent_archive_with_or_without_git(self):
        root = self.configure_archive_routine()
        for git_root in (False, True):
            if git_root:
                subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
                subprocess.run(['git', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
                                'commit', '-q', '--allow-empty', '-m', 'fixture'], cwd=root, env=GIT_ENV, check=True)
            for mode in ('eod', 'weekly'):
                with self.subTest(git_root=git_root, mode=mode):
                    result = self.run_archive_routine(mode)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('Failed queries: none.', result.stdout)
                    self.assertIn('not applicable: no closed-lane archive', result.stdout)
                    if git_root:
                        self.assertRegex(result.stdout, r'STATE commit: [0-9a-f]{40}\b')
                    else:
                        self.assertIn('STATE commit: not applicable (coordinator folder is not a Git worktree)',
                                      result.stdout)
        self.assertIn(['lane', 'brief', 'example', '--json'], self.calls())
        self.assertTrue(any(call[:3] == ['gh', 'api', '-X'] for call in self.calls()))

    def test_routines_keep_bad_archives_and_failed_git_reads_unknown(self):
        root = self.configure_archive_routine()
        archive = root / 'STATE-archive.md'
        for problem in ('corrupt archive', 'archive directory', 'dangling archive link', 'unborn Git HEAD'):
            if problem == 'corrupt archive':
                archive.write_bytes(b'\xff')
            elif problem == 'archive directory':
                archive.mkdir()
            elif problem == 'dangling archive link':
                archive.symlink_to('missing.md')
            else:
                subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
                archive.write_text('# Closed lanes\n')
            for mode in ('eod', 'weekly'):
                with self.subTest(problem=problem, mode=mode):
                    result = self.run_archive_routine(mode)
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    if problem == 'unborn Git HEAD':
                        self.assertIn('`local STATE commit`: git read failed', result.stdout)
                        self.assertIn('STATE commit: unknown', result.stdout)
                        self.assertNotIn('`closed archives`:', result.stdout)
                    else:
                        self.assertIn('`closed archives`: archive coverage unknown', result.stdout)
                        self.assertNotIn('not applicable: no closed-lane archive', result.stdout)
                        self.assertNotIn('`local STATE commit`:', result.stdout)
            if archive.is_dir():
                archive.rmdir()
            else:
                archive.unlink(missing_ok=True)

    def test_dot_and_named_roots_use_the_same_project_identity(self):
        root = self.dir / 'drifted-local'
        previous = self.tmp / 'previous.json'
        self.audit(root.name, extra=('--json-out', str(previous)))
        for mode in ('morning', 'eod', 'weekly', 'audit'):
            options = ('--previous', str(previous)) if mode in ('weekly', 'audit') else ()
            with self.subTest(mode=mode):
                named = self.run_script(mode, '--root', root.name, '--today', TODAY, *options)
                dot = self.run_script(mode, '--root', '.', '--today', TODAY, *options, cwd=root)
                for result in (named, dot):
                    if mode != 'audit':
                        self.assertTrue(result.stdout.startswith(f'# {mode} for {root.name}\n'), result.stdout)
                    if mode in ('weekly', 'audit'):
                        self.assertRegex(result.stdout, r'drifted-local/STATE\.md:\d+.*drifted-coord.*second week')

    def test_unwritable_audit_json_is_not_a_finding(self):
        for mode in ('weekly', 'audit'):
            with self.subTest(mode=mode):
                result = self.run_script(mode, '--root', 'clean-local', '--today', TODAY,
                                         '--json-out', str(self.tmp))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('could not write audit JSON', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertNotIn('Saved audit JSON', result.stdout)
                self.assertIn('No audit rows.', result.stdout)

    def test_nonpositive_state_budget_is_a_usage_error(self):
        for mode in ('weekly', 'audit'):
            for value in ('0', '-1'):
                with self.subTest(mode=mode, value=value):
                    result = self.run_script(mode, '--root', 'clean-local', '--state-words', value)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('--state-words must be positive', result.stderr)
        self.assertEqual(self.calls(), [])

    def test_weekly_state_budget_override_reaches_the_drift_receipt(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text('{"repos": ["example/project"], "me": "reader"}')
        self.respond({'gh api search/issues': {'out': '{"total_count": 0, "items": []}'}})
        result = self.run_script('weekly', '--root', root.name, '--state-words', '10', '--today', TODAY)
        receipt = (root / 'STATE-DRIFT.md').read_text()
        self.assertRegex(receipt, r'STATE=\d+/10!')
        self.assertRegex(result.stdout, r'\| state-budget \| clean-coord \| \d+/10 words')

    def test_morning_reads_brief_disk_and_asks(self):
        root = self.dir / 'clean-local'
        state = root / 'STATE.md'
        state.write_text(state.read_text().replace('1. none', '1. Merge example/project#7.'))
        self.respond({'lane brief example': self.brief(),
                      'gh api graphql': {'out': json.dumps({'data': {'repository': {'pullRequest': {
                          'url': 'https://github.com/example/project/pull/7', 'state': 'MERGED', 'isDraft': False,
                          'mergeable': 'UNKNOWN', 'mergeStateStatus': 'UNKNOWN', 'isInMergeQueue': False,
                          'mergedAt': '2026-11-28T09:00:00Z', 'headRefOid': 'a' * 40,
                          'commits': {'nodes': []}, 'timelineItems': {'nodes': []},
                          'reviewThreads': {'nodes': [], 'pageInfo': {'hasNextPage': False}}}}}})},
                      'gh api --paginate': {'out': '[[]]'}})
        result = self.run_script('morning', '--root', 'clean-local', '--project', 'example', '--fleet', 'fleet.md')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out = result.stdout
        self.assertIn('- example: questions 1, working 2; next to move: example-3 (owner: question)', out)
        self.assertIn('not checked: no coordination.json', out)
        self.assertRegex(out, r'GiB free on .*; floor 1 GiB \(fleet file\)')
        self.assertNotIn('## Unread notes', out)
        self.assertIn("DON'T ASK example/project#7: merged 2026-11-28T09:00:00Z\n  https://", out)

    def test_asks_follow_lane_rows_and_keep_other_repos(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text('{"repos": ["example/project"]}')
        state = root / 'STATE.md'
        state.write_text(state.read_text()
                         .replace('1. none', '1. Merge W12 (row below), then other/project#12 and #12.')
                         .replace('reports/W12-REPORT.md | Active', 'reports/W12-REPORT.md; #9 | Active'))
        module = load_script(SCRIPT)
        asks = module.load_asks()
        with mock.patch.object(module, 'load_asks', return_value=asks), mock.patch.object(asks, 'check') as check:
            module.open_asks(root)
        self.assertEqual(check.call_args_list, [mock.call('other/project', 12),
                                                mock.call('example/project', 12), mock.call('example/project', 9)])

    def test_drift_and_open_asks_agree_on_qualified_refs(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text(json.dumps({
            'repos': ['one/core', 'two/core'], 'aliases': {'engine': 'one/core'},
        }))
        module = load_script(SCRIPT)
        morning, asks = module.load_morning(), module.load_asks()
        morning.configure(root)
        for text, expected in (
            ('engine#12/#13', [('one/core', 12), ('one/core', 13)]),
            ('two/core#12/#13', [('two/core', 12), ('two/core', 13)]),
            ('https://github.com/one/core/pull/7', [('one/core', 7)]),
            ('core#12', []),
        ):
            with self.subTest(text=text):
                state = f'## Needs the human\n1. Merge {text}.\n'
                (root / 'STATE.md').write_text(state)
                client = mock.Mock()
                client.failures = []
                client.gh.return_value = None
                with mock.patch.object(morning, 'run_read', return_value='head'), \
                     mock.patch.object(morning, 'old_folders', return_value=[]):
                    drift, _ = morning.drift(client, state, module.utc_now(), None)
                with mock.patch.object(module, 'load_asks', return_value=asks), mock.patch.object(asks, 'check') as check:
                    rows, note = module.open_asks(root)
                self.assertIsNone(note)
                self.assertEqual(check.call_args_list, [mock.call(repo, num) for repo, num in expected])
                self.assertEqual(client.gh.call_args_list, [mock.call('api', f'repos/{repo}/issues/{num}')
                                                            for repo, num in expected])
                if not expected:
                    self.assertIn('- core#12: unknown', drift)
                    self.assertEqual(rows[0]['ref'], 'core#12')
                    self.assertTrue(rows[0]['reason'].startswith('unknown:'))

    def test_object_repo_is_unknown_in_asks_and_store_discovery(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text('{"repos": [{"repo": "example/project"}]}')
        (root / 'STATE.md').write_text('## Needs the human\n1. Merge #7.\n')
        module = load_script(SCRIPT)
        rows, note = module.open_asks(root)
        self.assertFalse(rows)
        self.assertIn('repos must be a nonempty owner/name list', note)
        repos, notes = module.coordination_repos(root)
        self.assertNotIn('example/project', repos)
        self.assertIn('repos must be a nonempty owner/name list', notes[0][2])

    def test_dangling_checker_config_is_not_a_skip(self):
        (self.dir / 'clean-local/coordination.json').symlink_to('missing.json')
        result = self.run_script('morning', '--root', 'clean-local')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('unknown: cannot read coordination.json', result.stdout)

    def test_undecodable_lane_brief_is_unknown(self):
        (self.bin / 'lane').write_text("#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(b'\\xff')\n")
        result = self.run_script('morning', '--root', 'clean-local', '--project', 'clean')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('lane brief failed: UnicodeDecodeError', result.stdout)

    def test_invalid_utf8_config_is_reported_as_unknown(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_bytes(b'\xff')
        result = self.run_script('weekly', '--root', 'clean-local')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('unknown: cannot load project configuration:', result.stdout)
        self.assertNotIn('Traceback', result.stderr)

    def test_unknown_activity_in_title_does_not_mark_checker_incomplete(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').touch()
        module = load_script(SCRIPT)
        stdout = '## PRs\n- Activity unknown after refresh\n- Failed queries: 0\n'
        with mock.patch.object(module.subprocess, 'run', return_value=types.SimpleNamespace(returncode=0, stdout=stdout)):
            self.assertEqual(module.run_checker(root, 'morning'), (stdout.strip(), True))

    def test_unknown_ask_and_incomplete_checker_are_not_clean(self):
        root = self.dir / 'clean-local'
        state = root / 'STATE.md'
        state.write_text(state.read_text().replace('1. none', '1. Merge example/project#7.'))
        self.respond({'gh api graphql': {'out': '', 'exit': 1}})
        result = self.run_script('morning', '--root', 'clean-local')
        self.assertEqual(result.returncode, 2)
        self.assertIn("DON'T ASK example/project#7: unknown: gh exited 1", result.stdout)

    def test_brief_failure_shows_exit_and_command_diagnostic(self):
        for stream in ('out', 'err'):
            with self.subTest(stream=stream):
                response = {'out': '', 'exit': 2, stream: 'project not registered\nmore details'}
                self.respond({'lane brief example': response})
                result = self.run_script('weekly', '--root', 'clean-local', '--project', 'example')
                self.assertEqual(result.returncode, 2)
                self.assertIn('- example: unknown (lane brief exited 2: project not registered)', result.stdout)
                self.assertNotIn('JSONDecodeError', result.stdout)
                self.assertIn('no floor', result.stdout)

    def test_weekly_checks_non_default_lane_prefix(self):
        root = self.dir / 'clean-local'
        (root / 'PEOPLE.md').write_text('# People\n')
        (root / 'STATE-archive.md').write_text('# Closed lanes\n')
        store = self.tmp / 'review-store'
        self.commit_review_store(store, '2026-11-28T09:00:00Z')
        self.configure_review_store(store)
        state = root / 'STATE.md'
        state.write_text(state.read_text().replace('W12', 'F12').replace('1. none', '1. Merge F12.')
                         .replace('reports/F12-REPORT.md |', 'reports/F12-REPORT.md; #7 |'))
        coordination = root / 'COORDINATION.md'
        coordination.write_text(coordination.read_text().replace('Lane prefix: W', 'Lane prefix: F')
                                .replace('lanes/W12-fix.md', 'lanes/F12-fix.md').replace('--label W<n>', '--label F12'))
        prompt = root / 'lanes/F12-fix.md'
        (root / 'lanes/W12-fix.md').rename(prompt)
        content = prompt.read_text().replace('W12', 'F12')
        prompt.write_text(content + '\n' + 'word ' * (801 - len(content.split())))
        old_folder = root / 'f12-output'
        old_folder.mkdir()
        os.utime(old_folder, (0, 0))
        subprocess.run(['git', 'init', '-q'], cwd=root, env=GIT_ENV, check=True)
        subprocess.run(['git', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
                        'commit', '-q', '--allow-empty', '-m', 'fixture'], cwd=root, env=GIT_ENV, check=True)
        self.respond({'gh api -X': {'out': '{"total_count": 0, "items": [], "incomplete_results": false}'},
                      'gh pr list': {'out': '[]'},
                      'gh api graphql': {'out': json.dumps({'data': {'repository': {'pullRequest': {
                          'url': 'https://github.com/example/project/pull/7', 'state': 'MERGED', 'isDraft': False,
                          'mergeable': 'UNKNOWN', 'mergeStateStatus': 'UNKNOWN', 'isInMergeQueue': False,
                          'mergedAt': '2026-11-28T09:00:00Z', 'headRefOid': 'a' * 40,
                          'commits': {'nodes': []}, 'timelineItems': {'nodes': []},
                          'reviewThreads': {'nodes': [], 'pageInfo': {'hasNextPage': False}}}}}})},
                      'gh api --paginate': {'out': '[[]]'}})
        markdown = coordination.read_text()
        for source, extra, text in (
            ('markdown fallback', {}, markdown.replace('Lane prefix: F', 'Lane prefix: `F`')),
            ('JSON override', {'lane_prefix': 'F'}, markdown.replace('Lane prefix: F', 'Lane prefix: Z')),
        ):
            with self.subTest(source=source):
                config = {'repos': ['example/project'], 'me': 'tester', **extra}
                (root / 'coordination.json').write_text(json.dumps(config))
                coordination.write_text(text)
                result = self.run_script('weekly', '--root', 'clean-local', '--fleet', 'fleet.md', '--today', TODAY)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('Failed queries: none.', result.stdout)
                self.assertIn('F12=801/800!', result.stdout)
                self.assertEqual((root / 'STATE-DRIFT-folders.txt').read_text(), 'f12-output\t0 bytes\n')
                self.assertIn("DON'T ASK example/project#7: merged", result.stdout)
                self.assertNotIn('launch-line', result.stdout)

    def test_weekly_checker_reports_config_error_instead_of_usage(self):
        root = self.dir / 'clean-local'
        (root / 'coordination.json').write_text('{"repos": ["example/project"], "lane_prefix": "FF"}')
        self.respond({'gh pr list': {'out': '[]'}})
        result = self.run_script('weekly', '--root', 'clean-local')
        self.assertEqual(result.returncode, 2)
        self.assertIn('unknown: morning.py exited 2 morning.py: error: Cannot load project configuration:', result.stdout)
        self.assertEqual(result.stdout.count('lane_prefix must be one uppercase letter or lowercase letters followed by -w'), 2)
        self.assertNotIn('usage:', result.stdout)

    def test_disk_floor_uses_local_paths_not_machines(self):
        module = load_script(SCRIPT)
        root = self.dir / 'clean-local'
        fleet_file = self.dir / 'fleet.md'
        for syntax, target in (
            ('Disk floor: 50 GiB', root),
            ('Disk floor: 50 GiB free on `/mnt/example.data`.', pathlib.Path('/mnt/example.data')),
            ('Disk floor on worker-a: 50 GiB', None),
            ('Disk floor: 50 GiB free on worker-a', None),
        ):
            with self.subTest(syntax=syntax):
                fleet_file.write_text(syntax + '\n')
                with mock.patch.object(module.shutil, 'disk_usage', return_value=types.SimpleNamespace(free=10 * 2**30)) as usage:
                    line, outcome = module.disk_line(root, module.fleet_info(fleet_file))
                if target is None:
                    self.assertEqual(outcome, module.Outcome.UNKNOWN)
                    usage.assert_not_called()
                    self.assertIn('unknown: unsupported disk floor', line)
                    self.assertNotIn('below the floor', line)
                else:
                    self.assertEqual(outcome, module.Outcome.FINDINGS)
                    usage.assert_called_once_with(target)
                    self.assertIn('floor 50 GiB (fleet file)', line)
                    self.assertIn('below the floor', line)

    def test_disk_unknown_makes_an_otherwise_clean_routine_incomplete(self):
        fleet_file = self.dir / 'fleet.md'
        for syntax in ('Disk floor on worker-a: 50 GiB', 'Disk floor 50 GiB',
                       'Disk floor: 50 GiB\nDisk floor: 70 GiB'):
            with self.subTest(syntax=syntax):
                fleet_file.write_text(syntax + '\n')
                result = self.run_script('morning', '--root', 'clean-local', '--fleet', 'fleet.md')
                self.assertIn('unknown: unsupported disk floor', result.stdout)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_disk_findings_do_not_hide_unknown_reads(self):
        fleet_file = self.dir / 'fleet.md'
        fleet_file.write_text('Disk floor: 50 GiB\n')
        module = load_script(SCRIPT)
        args = ['morning', '--root', str(self.dir / 'clean-local'), '--fleet', str(fleet_file)]
        with mock.patch.object(module.shutil, 'disk_usage', return_value=types.SimpleNamespace(free=10 * 2**30)), \
             mock.patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(module.main(args), 1)
            self.assertIn('below the floor', output.getvalue())
            with mock.patch.object(module, 'lane_brief', return_value=('unknown: lane brief failed', False)):
                output.truncate(0)
                output.seek(0)
                self.assertEqual(module.main(args + ['--project', 'example']), 2)
                self.assertIn('below the floor', output.getvalue())
                self.assertIn('unknown: lane brief failed', output.getvalue())

    def test_fleet_template_names_supported_disk_floor_syntax(self):
        template = (SCRIPT.parent.parent / 'references/fleet-template.md').read_text()
        self.assertIn('`Disk floor: <N> GiB`', template)
        self.assertIn('Disk floor: <N> GiB free on `<absolute-path>`', template)
        self.assertIn('Host names are not supported', template)

    def test_eod_reports_unpushed_commits_from_local_upstream(self):
        root = self.dir / 'clean-local'

        def git(*args):
            return subprocess.check_output(['git', '-c', 'commit.gpgsign=false', '-c',
                                            'core.hooksPath=/dev/null', *args], cwd=root,
                                           env=GIT_ENV, text=True).strip()

        git('init', '-q', '-b', 'main')
        git('commit', '-q', '--allow-empty', '-m', 'upstream tip')
        git('commit', '-q', '--allow-empty', '-m', 'local change 1')
        git('commit', '-q', '--allow-empty', '-m', 'local change 2')
        args = ('eod', '--root', 'clean-local')
        result = self.run_script(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('no upstream', result.stdout)

        git('remote', 'add', 'origin', str(self.tmp / 'unreachable.git'))
        upstream = 'refs/remotes/origin/main'
        git('update-ref', upstream, 'HEAD~2')
        git('branch', '--set-upstream-to=origin/main')
        before = git('show-ref')
        result = self.run_script(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('2 unpushed commits', result.stdout)
        self.assertEqual(git('show-ref'), before)

        git('update-ref', '-d', upstream)
        result = self.run_script(*args)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('unknown: could not count commits against the local upstream', result.stdout)

    def test_unreachable_machine_is_reported(self):
        self.respond({'lane brief example': self.brief(exit_code=1, uncertain=True, unreachable=['worker-b'])})
        result = self.run_script('morning', '--root', 'clean-local', '--project', 'example')
        self.assertEqual(result.returncode, 2)
        self.assertIn('unreachable (tasks there unknown): worker-b; partly unconfirmed', result.stdout)

    def test_checker_mode_per_routine(self):
        """morning runs the sweep; eod and weekly run --check --no-save; the wrapper itself writes nothing."""
        root = self.dir / 'clean-local'
        fake = self.tmp / 'scripts'
        shutil.copytree(SCRIPT.parent, fake)
        checker = (fake / 'morning.py').read_text().rsplit('if __name__', 1)[0]
        (fake / 'morning.py').write_text(checker +
            'if __name__ == "__main__":\n'
            '    import sys\n'
            '    open(os.environ["FAKE_LOG"], "a").write(json.dumps(["morning.py", *sys.argv[1:]]) + "\\n")\n'
            '    print("checker ran")\n')
        (root / 'coordination.json').write_text('{"repos": ["example/project"]}')
        before = sorted(p.relative_to(root) for p in root.rglob('*'))
        self.respond({'gh pr list': {'out': '[]'}})
        for routine in ('morning', 'eod', 'weekly'):
            result = subprocess.run([sys.executable, str(fake / 'coordinator.py'), routine, '--root', str(root),
                                     '--today', TODAY], capture_output=True, text=True, timeout=60, check=False,
                                     env={**os.environ, 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                                          'HOME': str(self.tmp / 'home'), 'FAKE_LOG': str(self.log),
                                          'FAKE_RESPONSES': str(self.responses)})
            self.assertIn('checker ran', result.stdout, result.stderr)
        modes = [call[3:] for call in self.calls() if call[0] == 'morning.py']
        self.assertEqual(modes, [[], ['--check', '--no-save'], ['--check', '--no-save']])
        self.assertEqual(sorted(p.relative_to(root) for p in root.rglob('*')), before)
        # Exit 0 with failed queries is still unknown, not a clean read.
        (fake / 'morning.py').write_text(checker +
            'if __name__ == "__main__":\n    print("## Failed queries\\n- `x`: timeout")\n')
        result = subprocess.run([sys.executable, str(fake / 'coordinator.py'), 'eod', '--root', str(root)],
                                capture_output=True, text=True, timeout=60, check=False,
                                env={**os.environ, 'FAKE_LOG': str(self.log)})
        self.assertEqual(result.returncode, 2)
        self.assertIn('unknown: some reads failed', result.stdout)

    def test_weekly_digest_and_json_out(self):
        out = self.tmp / 'AUDIT.json'
        with (self.dir / 'drifted-local/reports/SKILL-FRICTION.md').open('a') as friction:
            friction.write('\n- retired 2026-10-01: prefixed row | covered | checklist | none\n'
                           '\n## Retired\n\n- 2026-10-02: section row | mechanics | issue #1 | follow up\n')
        result = self.run_script('weekly', '--root', 'drifted-local', '--fleet', 'fleet.md', '--today', TODAY,
                                 '--json-out', str(out))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('## Audit', result.stdout)
        self.assertIn('| `drifted-local/STATE.md:15` | stale-fact |', result.stdout)
        self.assertIn('- line 3 (39d, generic ?): 2026-10-20: told the human', result.stdout)
        self.assertIn('- line 4 (2d, generic y)', result.stdout)
        self.assertNotIn('prefixed row', result.stdout)
        self.assertNotIn('section row', result.stdout)
        self.assertNotIn('Archive candidates', result.stdout)
        self.assertNotIn('STATE.md:16: W11', result.stdout)
        self.assertEqual(json.loads(out.read_text())['date'], TODAY)
        self.assertEqual([line for line in result.stderr.splitlines() if line.startswith('weekly: ')], [
            'weekly: lane brief', 'weekly: shared checker', 'weekly: disk', 'weekly: open asks',
            'weekly: coordination audit', 'weekly: private review store', 'weekly: friction lines'])

    def configure_review_store(self, path):
        root = self.dir / 'clean-local'
        coordination = root / 'COORDINATION.md'
        coordination.write_text(coordination.read_text() + f'''

## Repositories

| Repo | Coordinator checkout | Merge owner / policy | Conflict method | WIP limit | Review profile |
|---|---|---|---|---|---|
| `example/project` | checkout | owner | merge | 1 | `{path}` |
''')

    def commit_review_store(self, path, date):
        path.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=path, env=GIT_ENV, check=True)
        (path / 'learnings.md').write_text('# Learnings\n')
        subprocess.run(['git', 'add', 'learnings.md'], cwd=path, env=GIT_ENV, check=True)
        subprocess.run(['git', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null',
                        'commit', '-q', '-m', 'add learning'], cwd=path,
                       env=dated_git_env(date), check=True)

    def merged_prs(self):
        return {'gh pr list': {'out': json.dumps([
            {'number': 17, 'title': 'Recently merged', 'mergedAt': '2026-11-27T10:00:00Z',
             'url': 'https://github.com/example/project/pull/17'}])}}

    def test_review_store_opt_out_overrides_configured_repo_list(self):
        root = self.dir / 'clean-local'
        self.configure_review_store('none')
        coordination = root / 'COORDINATION.md'
        with coordination.open('a') as table:
            table.write('| `example/blank` | checkout | owner | merge | 1 | |\n')
        (root / 'coordination.json').write_text(json.dumps({
            'repos': ['Example/Project', 'example/config-only'],
        }))
        module = load_script(SCRIPT)
        today = dt.date.fromisoformat(TODAY)
        with mock.patch.object(module, 'review_store_path', return_value=(root, None)) as store_path, \
             mock.patch.object(module, 'store_commit_date', return_value=(dt.datetime.combine(today, dt.time()), None)), \
             mock.patch.object(module, 'merged_pull_requests', return_value=([], None)) as merged:
            lines, rows = module.private_review_store_check(root, today)
        self.assertEqual(rows, [])
        self.assertIn('- `example/project`: skipped (Review profile: none)', lines)
        self.assertEqual(store_path.call_args_list, [mock.call('example/blank', None),
                                                     mock.call('example/config-only', None)])
        cutoff = today - dt.timedelta(days=7)
        self.assertEqual(merged.call_args_list, [mock.call('example/blank', cutoff),
                                                mock.call('example/config-only', cutoff)])

    def test_weekly_flags_stale_review_store_after_recent_merge(self):
        store = self.tmp / 'stale-store'
        self.commit_review_store(store, '2026-11-01T12:00:00Z')
        self.configure_review_store(store)
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('## Private review store', result.stdout)
        self.assertIn('`example/project`', result.stdout)
        self.assertIn('last commit 2026-11-01', result.stdout)
        self.assertIn('1 PR merged since 2026-11-21', result.stdout)
        self.assertIn('review-store-stale', result.stdout)

    def test_weekly_accepts_fresh_review_store_after_recent_merge(self):
        store = self.tmp / 'fresh-store'
        self.commit_review_store(store, '2026-11-27T12:00:00Z')
        self.configure_review_store(store)
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('last commit 2026-11-27', result.stdout)
        self.assertNotIn('review-store-stale', result.stdout)

    def test_weekly_does_not_require_store_change_without_recent_merges(self):
        store = self.tmp / 'quiet-store'
        self.commit_review_store(store, '2026-11-01T12:00:00Z')
        self.configure_review_store(store)
        self.respond({'gh pr list': {'out': '[]'}})
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('0 PRs merged since 2026-11-21', result.stdout)
        self.assertNotIn('review-store-stale', result.stdout)

    def test_weekly_unreadable_alias_file_is_unknown(self):
        home = self.tmp / 'home'
        review_stores = home / '.pi/pr-reviews'
        store = review_stores / 'example/project'
        store.parent.mkdir(parents=True)
        self.commit_review_store(store, '2026-11-28T09:00:00Z')
        self.configure_review_store('')  # Blank cell uses the default store and aliases.
        (review_stores / 'aliases.json').write_bytes(b'\xff')
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY, env_extra={'HOME': str(home)})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('aliases.json is unreadable or invalid', result.stdout)

    def test_weekly_treats_unreadable_review_store_as_unknown(self):
        self.configure_review_store(self.tmp / 'missing-store')
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('## Private review store', result.stdout)
        self.assertIn('review-store-unknown', result.stdout)
        self.assertIn('unknown', result.stdout.lower())

    def test_weekly_treats_unreadable_store_config_as_unknown(self):
        store = self.tmp / 'configured-store'
        self.commit_review_store(store, '2026-11-27T12:00:00Z')
        self.configure_review_store(store)
        (self.dir / 'clean-local/coordination.json').write_text('{bad json')
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('review-store-unknown', result.stdout)
        self.assertIn('coordination.json is unreadable', result.stdout)

    def test_weekly_marks_repeated_stale_review_store_row(self):
        store = self.tmp / 'repeated-store'
        self.commit_review_store(store, '2026-11-01T12:00:00Z')
        self.configure_review_store(store)
        self.respond(self.merged_prs())
        first = self.tmp / 'week-one.json'
        initial = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY,
                                  '--json-out', str(first))
        self.assertEqual(initial.returncode, 1, initial.stdout + initial.stderr)
        repeated = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY,
                                   '--previous', str(first))
        self.assertEqual(repeated.returncode, 1, repeated.stdout + repeated.stderr)
        self.assertIn('review-store-stale', repeated.stdout)
        self.assertIn('**second week: goes to the human**', repeated.stdout)
        self.assertNotIn('previous audit /', repeated.stdout)

    def test_weekly_rejects_dot_repository_components(self):
        self.configure_review_store(self.tmp / 'unused-store')
        coordination = self.dir / 'clean-local/COORDINATION.md'
        coordination.write_text(coordination.read_text().replace('example/project', '../outside'))
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertIn('no repositories in COORDINATION.md or coordination.json', result.stdout)
        self.assertEqual(self.calls(), [])

    def test_weekly_checks_repository_lists_and_reports_bad_entries(self):
        store = self.tmp / 'shared-store'
        self.commit_review_store(store, '2026-11-27T12:00:00Z')
        root = self.dir / 'clean-local'
        (root / 'COORDINATION.md').write_text(f'''## Other repositories
| Repo | Review profile |
|---|---|
| stranger/ignore | none |

## Repositories <!-- actual inventory -->
```text
```sh
| stranger/example | none |
```
| Repository | Review profile |
|:---|---:|
| example/first (First/Team), `example/second` | `{store}` |
| ../outside, example/third | none |
''')
        (root / 'coordination.json').write_text(json.dumps({'repos': ['example/third'], 'me': 'reader'}))
        (root / 'PEOPLE.md').write_text('# People\n')
        self.respond({**self.merged_prs(),
                      'gh api -X': {'out': '{"total_count": 0, "items": [], "incomplete_results": false}'}})
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertIn('Failed queries: none.', result.stdout)
        self.assertIn('COORDINATION.md:14: expected comma-separated owner/repo', result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('review-store-unknown', result.stdout)
        self.assertIn('`example/third`: skipped (Review profile: none)', result.stdout)
        for repo in ('example/first', 'example/second'):
            self.assertIn(f'`{repo}`: last commit 2026-11-27', result.stdout)
        self.assertNotIn('stranger/ignore', result.stdout)
        self.assertNotIn('COORDINATION.md:9:', result.stdout)  # Fenced example, not a table row.
        self.assertEqual([call[4] for call in self.calls() if call[:3] == ['gh', 'pr', 'list']],
                         ['example/first', 'example/second'])

    def test_weekly_preserves_markdown_link_labels_in_repository_table(self):
        store = self.tmp / 'linked-store'
        self.commit_review_store(store, '2026-11-27T12:00:00Z')
        self.configure_review_store(store)
        coordination = self.dir / 'clean-local/COORDINATION.md'
        coordination.write_text(coordination.read_text()
                                .replace('`example/project`',
                                         '[example/project](https://github.com/example/project)')
                                .replace(f'`{store}`', f'[{store}](file://{store})'))
        self.respond(self.merged_prs())
        result = self.run_script('weekly', '--root', 'clean-local', '--today', TODAY)
        self.assertIn('`example/project`', result.stdout)
        self.assertIn('last commit 2026-11-27', result.stdout)


class WatchTests(Base):
    WATCH_FAKE = '''#!/usr/bin/env python3
import json, os, pathlib, sys
log = pathlib.Path(os.environ['FAKE_LOG'])
count = int(os.environ.get('FAKE_ATTEMPT', len(log.read_text().splitlines()) if log.exists() else 0))
with log.open('a') as output:
    output.write(json.dumps([pathlib.Path(sys.argv[0]).name, *sys.argv[1:]]) + '\\n')
responses = json.loads(pathlib.Path(os.environ['FAKE_RESPONSES']).read_text())
response = responses[min(count, len(responses) - 1)]
if 'raw_bytes' in response:
    sys.stdout.buffer.write(bytes.fromhex(response['raw_bytes']))
else:
    sys.stdout.write(response['raw'] if 'raw' in response else json.dumps(response.get('out', {})))
sys.stderr.write(response.get('err', ''))
sys.exit(response.get('exit', 0))
'''

    def setUp(self):
        super().setUp()
        lane = self.bin / 'lane'
        lane.write_text(self.WATCH_FAKE)
        lane.chmod(0o755)

    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('coordinator_watch_under_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def run_watch(self, responses, *, max_hours=6, advance=0, durations=None,
                  initial_cursor='', stdout=None, stderr=None):
        self.responses.write_text(json.dumps(responses))
        module = self.load()
        env = {**os.environ, 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
               'FAKE_LOG': str(self.log), 'FAKE_RESPONSES': str(self.responses),
               'XDG_CACHE_HOME': str(self.tmp / 'cache')}
        now = [0.0]
        sleeps = []
        attempts = 0
        self.watch_timeouts = []

        def clock():
            return now[0]

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        def run(command, **kwargs):
            nonlocal attempts
            self.watch_timeouts.append(kwargs['timeout'])
            response_index = attempts
            response = responses[min(response_index, len(responses) - 1)]
            attempts += 1
            kwargs['env'] = {**kwargs['env'], 'FAKE_ATTEMPT': str(response_index)}
            if response.get('timeout'):
                now[0] += response['timeout']
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            result = subprocess.run(command, **kwargs)
            duration = durations[response_index] if durations else advance
            now[0] += duration
            if durations and duration > kwargs['timeout']:
                raise subprocess.TimeoutExpired(command, kwargs['timeout'])
            return result

        with mock.patch.dict(os.environ, env, clear=False):
            cursor_path = module.watch_cursor_path('sample-coord')
            if initial_cursor:
                cursor_path.parent.mkdir(parents=True, exist_ok=True)
                cursor_path.write_text(initial_cursor + '\n')
            code = module.run_watch(types.SimpleNamespace(by='sample-coord', max_hours=max_hours),
                                    clock=clock, sleep=sleep, run=run, env=env,
                                    stdout=stdout or sys.stdout, stderr=stderr or sys.stderr)
        return code, sleeps, cursor_path, self.calls()

    def row(self, *, lane='example-7', task='Ship watch', state='needs', **extra):
        return dict(lane=lane, task=task, state=state, report='reports/7-REPORT.md', **extra)

    def result(self, cursor, rows=(), **extra):
        return dict(cursor=cursor, rows=list(rows), timed_out=not rows, stale=False,
                    partial=False, unreachable=[], observed_at='2026-11-28T12:00:00Z', **extra)

    def test_first_run_saves_cursor_after_slow_read_then_wakes_on_change(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, _, cursor_path, calls = self.run_watch([
                {'out': self.result('baseline')},
                {'out': self.result('changed', [self.row(attention='decision',
                                                         card={'question': 'Approve the watch?'}),
                                                self.row(lane='example-8', task='Try release', state='done')])},
            ], max_hours=2, durations=(60, 60))
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue(), 'example-7 | Ship watch | needs | decision: Approve the watch?\n'
                                             'example-8 | Try release | done | inspect report\n')
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertNotIn('--cursor', calls[0])
        self.assertEqual(calls[0][-3:], ['--timeout', '0', '--json'])
        self.assertEqual(self.watch_timeouts[0], 600)
        self.assertEqual(self.watch_timeouts[1], 1830)
        self.assertEqual(calls[1][:7], ['lane', 'wait', '--all', '--by', 'sample-coord',
                                        '--cursor', 'baseline'])

    def test_quiet_changes_advance_cursor_without_waking(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, _, cursor_path, calls = self.run_watch([
                {'out': self.result('baseline')},
                {'out': self.result('working-cursor', [self.row(state='working'),
                                                       self.row(lane='example-8', task='Start watch',
                                                                state='starting')])},
                {'out': self.result('unknown-cursor', [self.row(state='unknown')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue(), 'example-7 | Ship watch | unknown | inspect status\n')
        self.assertEqual(cursor_path.read_text(), 'unknown-cursor\n')
        self.assertEqual(len(calls), 3)
        self.assertIn('--cursor', calls[2])
        self.assertIn('working-cursor', calls[2])

    def test_output_uses_public_label_instead_of_internal_lane_name(self):
        module = self.load()
        self.assertEqual(
            module.watch_lines([self.row(lane='example-7', label='W539', state='done')]),
            ['W539 | Ship watch | done | inspect report'])

    def test_empty_task_is_rendered_without_failing_the_read(self):
        module = self.load()
        skipped = []
        rows = [self.row(task='', label='', state='done')]
        missing = self.row(state='done')
        missing.pop('task')
        missing.pop('label', None)
        rows.append(missing)
        lines = module.watch_lines(rows, skipped)
        self.assertEqual(lines, ['example-7 |  | done | inspect report'] * 2)
        self.assertEqual(skipped, [])

    def test_valid_rows_survive_an_odd_changed_row(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, _ = self.run_watch([
                {'out': self.result('baseline')},
                {'out': self.result('changed', [42, self.row(lane='example-8', state='done', task='')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertIn('example-8 |  | done | inspect report', stdout.getvalue())
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        failure_log = cursor_path.with_suffix('.failures.log')
        self.assertTrue(failure_log.exists())
        saved = json.loads(failure_log.read_text())
        self.assertEqual(saved['reason'], 'skipped invalid changed rows')
        self.assertEqual(saved['exit_code'], 0)

    def test_failed_wait_retries_after_thirty_seconds(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO):
            code, sleeps, _, calls = self.run_watch([
                {'out': {}, 'err': 'temporary failure', 'exit': 2},
                {'out': self.result('baseline')},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [30])
        self.assertEqual(len(calls), 3)

    def test_timeout_failures_are_logged_with_unknown_exit_code(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, _ = self.run_watch([
                {'timeout': 600}, {'timeout': 600}, {'timeout': 600},
            ], max_hours=1)
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [30, 30])
        self.assertIn('rc=unknown', stdout.getvalue())
        saved = json.loads(cursor_path.with_suffix('.failures.log').read_text())
        self.assertIsNone(saved['exit_code'])
        self.assertIn('timed out', saved['reason'])

    def test_three_consecutive_timeouts_exit_with_clear_message(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'timeout': 600},
                {'timeout': 600},
                {'timeout': 600},
            ], max_hours=1)
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [30, 30])
        self.assertEqual(calls, [])
        self.assertFalse(cursor_path.exists())
        self.assertIn('lane wait timed out after 600 s three times; check `lane status`',
                      stdout.getvalue())

    def test_warning_before_json_does_not_count_as_bad_json(self):
        document = json.dumps(self.result('baseline'))
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'raw': 'lane: warning: worker is asleep\n' + document},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertEqual(len(calls), 2)
        self.assertNotIn('bad JSON', stdout.getvalue())

    def test_nonzero_text_failure_reports_and_logs_captured_output(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'raw': 'worker output ' + ('x' * 500),
                 'err': 'worker stderr ' + ('y' * 500), 'exit': 2},
            ] * 3, max_hours=1)
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [30, 30])
        self.assertEqual(len(calls), 3)
        self.assertIn('lane wait exited 2 three times', stdout.getvalue())
        self.assertIn('rc=2', stdout.getvalue())
        self.assertIn('worker output ', stdout.getvalue())
        self.assertIn('worker stderr ', stdout.getvalue())
        failure_logs = list(cursor_path.parent.glob('*.failures.log'))
        self.assertEqual(len(failure_logs), 1)
        saved = json.loads(failure_logs[0].read_text())
        self.assertEqual(saved['exit_code'], 2)
        self.assertLessEqual(len(saved['stdout'].encode()), 400)
        self.assertLessEqual(len(saved['stderr'].encode()), 400)

    def test_failure_diagnostics_do_not_claim_an_unwritten_log(self):
        module = self.load()
        original = module.write_watch_cursor

        def fail_log(path, value):
            if path.suffixes[-2:] == ['.failures', '.log']:
                raise PermissionError('read-only cache')
            return original(path, value)

        with mock.patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.tmp / 'cache')}, clear=False), \
                mock.patch.object(module, 'write_watch_cursor', new=fail_log), \
                mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout, \
                mock.patch('sys.stderr', new_callable=__import__('io').StringIO) as stderr:
            code = module.run_watch(types.SimpleNamespace(by='sample-coord', max_hours=1),
                                    clock=iter([0, 0, 0, 0, 0, 0, 0, 0]).__next__,
                                    sleep=lambda _: None,
                                    run=lambda *args, **kwargs: subprocess.CompletedProcess(
                                        args[0], 0, 'not-json', 'diagnostic'),
                                    env=os.environ, stdout=stdout, stderr=stderr)
        self.assertEqual(code, 1)
        self.assertNotIn(' log=', stdout.getvalue())
        self.assertIn('cannot save watch failure log', stderr.getvalue())

    def test_bad_json_reports_and_logs_captured_output(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, _, cursor_path, _ = self.run_watch([
                {'raw': 'warning\nnot-json', 'err': 'lane diagnostic', 'exit': 0},
            ] * 3, max_hours=1)
        self.assertEqual(code, 1)
        self.assertIn('lane wait returned bad JSON three times', stdout.getvalue())
        self.assertIn('rc=0', stdout.getvalue())
        failure_log = cursor_path.with_suffix('.failures.log')
        self.assertTrue(failure_log.exists())
        saved = json.loads(failure_log.read_text())
        self.assertEqual(saved['stdout'][:400], 'warning\nnot-json')
        self.assertEqual(saved['stderr'], 'lane diagnostic')

    def test_three_consecutive_nonzero_exits_or_bad_json_exit_loudly(self):
        cases = (
            ({'out': {}, 'err': 'temporary failure', 'exit': 2}, 'lane wait exited 2 three times'),
            ({'raw': 'not json'}, 'lane wait returned bad JSON three times'),
            ({'raw': '[' * 2000 + '0' + ']' * 2000},
             'lane wait returned bad JSON three times'),
            ({'out': self.result('\ud800')}, 'lane wait returned bad JSON three times'),
            ({'raw_bytes': 'ff'},
             'lane wait returned bad JSON (output was not UTF-8) three times'),
        )
        for response, message in cases:
            with self.subTest(message=message), \
                    mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
                code, sleeps, _, _ = self.run_watch([response] * 3, max_hours=1)
            self.assertEqual(code, 1)
            self.assertEqual(sleeps, [30, 30])
            self.assertIn(message + '; check `lane status`', stdout.getvalue())

    def test_quiet_result_resets_consecutive_failure_count(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'out': {}, 'err': 'temporary failure', 'exit': 2},
                {'raw': 'not json'},
                {'out': self.result('baseline')},
                {'timeout': 600},
                {'out': {}, 'err': 'temporary failure', 'exit': 2},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=2)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [30, 30, 30, 30])
        self.assertEqual(len(calls), 6 - 1)
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertIn('example-7', stdout.getvalue())

    def test_mixed_failures_name_only_the_last_cause_once(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, _, _ = self.run_watch([
                {'timeout': 600},
                {'out': {}, 'err': 'temporary failure', 'exit': 2},
                {'raw': 'not json'},
            ], max_hours=1)
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [30, 30])
        self.assertIn('lane wait failed three times (last failure: lane wait returned bad JSON); '
                      'check `lane status`', stdout.getvalue())

    def test_output_failure_does_not_consume_the_changed_cursor(self):
        class BrokenOutput(__import__('io').StringIO):
            def flush(self):
                raise BrokenPipeError('closed output')

        code, _, cursor_path, calls = self.run_watch([
            {'out': self.result('baseline')},
            {'out': self.result('changed', [self.row(state='done')])},
        ], max_hours=2, stdout=BrokenOutput())
        self.assertEqual(code, 1)
        self.assertEqual(cursor_path.read_text(), 'baseline\n')
        self.assertEqual(len(calls), 2)

    def test_invalid_changed_rows_are_skipped_without_retry(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'out': self.result('baseline')},
                {'out': self.result('bad', [42])},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(calls), 3)
        self.assertIn('example-7', stdout.getvalue())
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertEqual(json.loads(cursor_path.with_suffix('.failures.log').read_text())['reason'],
                         'skipped invalid changed rows')

    def test_invalid_initial_rows_are_skipped_and_cursor_is_saved(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'out': self.result('bad', [42])},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertIn('example-7', stdout.getvalue())

    def test_unusable_cursors_are_not_saved_or_passed_to_subprocess(self):
        for cursor in ('bad\0cursor', '   ', ' leading', 'trailing '):
            with self.subTest(cursor=repr(cursor)), \
                    mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
                code, sleeps, cursor_path, calls = self.run_watch([
                    {'out': self.result(cursor)},
                    {'out': self.result('baseline', [42])},
                    {'out': self.result('changed', [self.row(state='done')])},
                ], max_hours=1)
            self.assertEqual(code, 0)
            self.assertEqual(sleeps, [30])
            self.assertEqual(cursor_path.read_text(), 'changed\n')
            self.assertNotIn(cursor, calls[-1])
            self.assertIn('example-7', stdout.getvalue())

    def test_surrogate_in_changed_row_is_skipped(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, _ = self.run_watch([
                {'out': self.result('baseline')},
                {'out': self.result('bad', [self.row(task='bad\ud800')])},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1)
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertIn('example-7', stdout.getvalue())
        self.assertEqual(json.loads(cursor_path.with_suffix('.failures.log').read_text())['reason'],
                         'skipped invalid changed rows')

    def test_invalid_saved_cursor_takes_a_fresh_cursor_and_continues(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'out': {}, 'err': 'lane: Cursor not recognized; run lane wait without --cursor', 'exit': 2},
                {'out': self.result('baseline')},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1, initial_cursor='old')
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertIn('taking a fresh cursor', stdout.getvalue())
        self.assertEqual(cursor_path.read_text(), 'changed\n')
        self.assertEqual(len(calls), 3)
        self.assertIn('--cursor', calls[0])
        self.assertNotIn('--cursor', calls[1])
        self.assertIn('baseline', calls[2])

    def test_invalid_cursor_recovery_wakes_on_actionable_baseline(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, sleeps, cursor_path, calls = self.run_watch([
                {'out': {}, 'err': 'lane: Cursor not recognized; run lane wait without --cursor', 'exit': 2},
                {'out': self.result('baseline', [self.row(state='done')])},
                {'out': self.result('changed', [self.row(state='done')])},
            ], max_hours=1, initial_cursor='old')
        self.assertEqual(code, 0)
        self.assertEqual(sleeps, [])
        self.assertIn('example-7 | Ship watch | done | inspect report', stdout.getvalue())
        self.assertEqual(cursor_path.read_text(), 'baseline\n')
        self.assertEqual(len(calls), 2)

    def test_invalid_cursor_is_kept_until_recovery_output_succeeds(self):
        class BrokenOutput(__import__('io').StringIO):
            def flush(self):
                raise BrokenPipeError('closed output')

        code, sleeps, cursor_path, calls = self.run_watch([
            {'out': {}, 'err': 'lane: Cursor not recognized; run lane wait without --cursor', 'exit': 2},
            {'out': self.result('baseline', [self.row(state='done')])},
        ], max_hours=1, initial_cursor='old', stdout=BrokenOutput())
        self.assertEqual(code, 1)
        self.assertEqual(sleeps, [])
        self.assertEqual(cursor_path.read_text(), 'old\n')
        self.assertEqual(len(calls), 2)

    def test_max_hours_message_tells_coordinator_to_restart(self):
        with mock.patch('sys.stdout', new_callable=__import__('io').StringIO) as stdout:
            code, _, cursor_path, calls = self.run_watch([
                {'out': self.result('baseline')},
            ], max_hours=0.25, advance=901)
        self.assertEqual(code, 1)
        self.assertIn('restart `coordinator.py watch`', stdout.getvalue())
        self.assertEqual(cursor_path.read_text(), 'baseline\n')
        self.assertEqual(len(calls), 1)

    def test_max_hours_rejects_non_finite_values(self):
        for value in ('nan', '1e307'):
            result = self.run_script('watch', '--by', 'sample-coord', '--max-hours', value)
            self.assertEqual(result.returncode, 2)
            self.assertIn('--max-hours must be a finite positive number', result.stderr)

    def test_cursor_file_is_per_name_under_xdg_cache_home(self):
        module = self.load()
        with mock.patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.tmp / 'cache')}, clear=False):
            first = module.watch_cursor_path('sample-coord')
            second = module.watch_cursor_path('other-coord')
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, self.tmp / 'cache/gambtho-skills/coordinator-watch')


class NowTests(Base):
    def test_now_is_utc(self):
        iso = self.run_script('now').stdout.strip()
        self.assertRegex(iso, r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        moment = dt.datetime.fromisoformat(iso.replace('Z', '+00:00'))
        self.assertLess(abs((dt.datetime.now(dt.timezone.utc) - moment).total_seconds()), 60)
        self.assertRegex(self.run_script('now', '--stamp').stdout.strip(), r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC$')


if __name__ == '__main__':
    unittest.main()
