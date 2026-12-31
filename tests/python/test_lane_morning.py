"""Offline CLI/transport contracts for the shared morning checker."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts/morning.py'

FAKE_GH = '''#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
p = pathlib.Path(os.environ['FAKE_LOG'])
prior = p.read_text().splitlines() if p.exists() else []
with p.open('a') as f:
    f.write(json.dumps({'args':args, 'notifier':os.environ.get('GH_NO_UPDATE_NOTIFIER')})+'\\n')
responses = json.loads(pathlib.Path(os.environ['FAKE_RESPONSES']).read_text())
r = responses[min(len(prior), len(responses)-1)]
if r.get('sleep'): time.sleep(r['sleep'])
if r.get('stderr'): sys.stderr.write(r['stderr'])
if r.get('raw') is not None: sys.stdout.write(r['raw'])
else:
    if '--include' in args:
        print('HTTP/2.0 200 OK\\r')
        for k,v in r.get('headers',{}).items(): print(k+': '+v+'\\r')
        print('\\r')
    print(json.dumps(r.get('body')))
sys.exit(r.get('exit',0))
'''


class MorningTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), 'shared morning checker missing')
        spec = importlib.util.spec_from_file_location('lane_morning', SCRIPT)
        assert spec is not None and spec.loader is not None
        self.m = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.m
        spec.loader.exec_module(self.m)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        gh = self.bin / 'gh'
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.log = self.root / 'calls.jsonl'
        self.responses = self.root / 'responses.json'
        self.responses.write_text(json.dumps([{'body': {'total_count': 0, 'items': [], 'incomplete_results': False}}]))
        self.env = patch.dict(os.environ, PATH=str(self.bin)+os.pathsep+os.environ['PATH'],
                              FAKE_LOG=str(self.log), FAKE_RESPONSES=str(self.responses))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.config = {'repos': ['example/project'], 'me': 'example-user'}
        self.save()
        for name in ('STATE', 'AGENTS', 'PEOPLE', 'COORDINATION', 'STATE-archive'):
            (self.root / (name+'.md')).write_text('')

    def save(self, base=None, sidecar=None):
        (self.root / 'coordination.json').write_text(json.dumps(self.config if base is None else base))
        if sidecar is not None:
            (self.root / 'coordination-checks.json').write_text(json.dumps(sidecar))

    def reply(self, *rows):
        self.responses.write_text(json.dumps(list(rows)))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.m.main(['--root', str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_missing_config_never_uses_home_defaults(self):
        (self.root / 'coordination.json').unlink()
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            self.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.calls())
        self.assertFalse((self.root / '.morning-last-run').exists())

    def test_configured_cwd_and_explicit_root(self):
        with patch.object(pathlib.Path, 'cwd', return_value=self.root):
            self.assertEqual(self.m.workspace_root(None), self.root)
            self.assertEqual(self.m.workspace_root(self.root), self.root)

    def test_base_and_sidecar_do_not_share_allowlists(self):
        self.save(sidecar={'limits': {'seconds': 300, 'queries': 10}, 'checkouts': [], 'disk': {}})
        self.m.configure(self.root)
        self.assertEqual(self.m.REPOS, ('example/project',))
        self.save(base={**self.config, 'limits': {'queries': 10}})
        with self.assertRaises(ValueError):
            self.m.configure(self.root)

    def test_sidecar_validation_precedes_network(self):
        for side in ({'typo': 1}, {'limits': {'queries': True}}, {'limits': {'seconds': 0}}, {'limits': {'queries': 601}}):
            with self.subTest(side=side):
                self.save(sidecar=side)
                with self.assertRaises(ValueError):
                    self.m.configure(self.root)
        self.assertFalse(self.calls())

    def test_no_default_login_or_allocation_helper(self):
        self.assertIsNone(self.m.ME)
        self.assertEqual(self.m.REPOS, ())
        self.assertFalse(hasattr(self.m, 'reserve_lane'))

    def test_archive_reader_accepts_canonical_legacy_and_mixed_history(self):
        cases = (
            (('STATE-archive.md',), '| current | canonical |\n'),
            (('CLOSED-2026-11.md',), '| W12 | legacy owner |\n'),
            (('STATE-archive.md', 'CLOSED-2026-11.md'),
             '| current | canonical |\n| W12 | legacy owner |\n'),
        )
        for names, expected in cases:
            with self.subTest(names=names):
                (self.root / 'STATE-archive.md').unlink(missing_ok=True)
                for path in self.root.glob('CLOSED-*.md'):
                    path.unlink()
                for name in names:
                    if name == 'STATE-archive.md':
                        (self.root / name).write_text('| current | canonical |\n')
                    else:
                        (self.root / name).write_text('| W12 | legacy owner |\n')
                self.assertEqual(self.m.read_archive(self.root, self.root), expected)

    def test_archive_permission_failures_are_not_absence(self):
        with patch.object(pathlib.Path, 'iterdir', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.m.read_archive(self.root, self.root)
        (self.root / 'STATE-archive.md').touch()
        with patch.object(self.m, 'read_text', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.m.read_archive(self.root, self.root)

    def test_legacy_prefixes_observe_full_ids_but_not_allocate_them(self):
        self.save(base={**self.config, 'lane_prefix': 'current-w',
                        'legacy_lane_prefixes': ['old-w', 'W', 'current-w', 'old-w']})
        self.m.configure(self.root)
        state = ('## Open lanes\n| old-w12 | example/project#1 | old-w12: retry |\n'
                 '| current-w12 | example/project#2 | current-w12: retry |\n'
                 '| W12 | example/project#3 | W12: retry |\n'
                 '| foreign-w12 | example/project#4 | foreign-w12: retry |\n')
        for number, owner in ((1, 'old-w12'), (2, 'current-w12'), (3, 'W12'), (4, 'unknown-owner')):
            with self.subTest(number=number):
                self.assertEqual(self.m.lane_for_ref(state, 'example/project', number), owner)
        archive = ('| old-w12 | done; old-w13 will continue |\n'
                   '| current-w12 | done |\n| W12 | done |\n')
        state += '- owner: old-w13\n'
        self.assertEqual([row[1] for row in self.m.closed_lane_owners(state, archive)],
                         ['old-w12', 'current-w12', 'W12'])
        for lane, observed, active in (('old-w12', True, False), ('W12', True, False),
                                      ('current-w12', True, True), ('foreign-w12', False, False),
                                      ('old-w12x', False, False)):
            with self.subTest(lane=lane):
                self.assertEqual(bool(re.fullmatch(self.m.lane_pattern(), lane)), observed)
                self.assertEqual(bool(re.fullmatch(self.m.lane_pattern(legacy=False), lane)), active)

    def test_legacy_prefix_config_resets_and_deduplicates(self):
        for extra in ({'lane_prefix': 'W', 'legacy_lane_prefixes': ['W', 'old-w', 'F', 'old-w']},
                      {'lane_prefix': 'current-w', 'legacy_lane_prefixes': []},
                      {'lane_prefix': 'current-w'}, {}):
            self.save(base={**self.config, **extra})
            self.m.configure(self.root)
            expected = ('W', 'old-w', 'F') if extra.get('legacy_lane_prefixes') else ()
            self.assertEqual(self.m.LEGACY_LANE_PREFIXES, expected)
            for lane in ('old-w12', 'F12'):
                self.assertEqual(bool(re.fullmatch(self.m.lane_pattern(), lane)), bool(expected))
            self.assertTrue(re.fullmatch(self.m.lane_pattern(), 'W12'))

    def test_invalid_legacy_prefix_config_preserves_published_settings(self):
        self.save(base={**self.config, 'legacy_lane_prefixes': ['old-w']})
        self.m.configure(self.root)
        pattern = self.m.lane_pattern()
        for value in (None, 'old-w', {}, [None], [1], [''], ['f'], ['FF'], ['OLD-w'], ['old'], ['old-w12'], ['../old-w']):
            with self.subTest(value=value):
                self.save(base={**self.config, 'lane_prefix': 'next-w', 'legacy_lane_prefixes': value})
                with self.assertRaisesRegex(ValueError, 'legacy_lane_prefixes'):
                    self.m.configure(self.root)
                self.assertEqual(self.m.lane_pattern(), pattern)
        self.assertFalse(self.calls())

    def test_check_collects_imported_lane_prompts(self):
        self.save(base={**self.config, 'lane_prefix': 'current-w', 'legacy_lane_prefixes': ['old-w']})
        (self.root / 'STATE.md').write_text('## Open lanes\n| old-w12 | open |\n| current-w12 | open |\n| W12 | open |\n| foreign-w12 | open |\n')
        lanes = self.root / 'lanes'
        lanes.mkdir()
        for owner in ('old-w12', 'current-w12', 'W12', 'foreign-w12'):
            (lanes / (owner + '-task.md')).write_text('word ' * 801)
        self.reply({'body': {'total_count': 0, 'items': [], 'incomplete_results': False}})
        code, out, _ = self.main('--check', '--no-save')
        self.assertEqual(code, 0)
        for owner in ('old-w12', 'current-w12', 'W12'):
            self.assertIn(owner + '=801/800!', out)
        self.assertNotIn('foreign-w12=801/800!', out)
        self.assertFalse((self.root / '.morning-last-run').exists())

    def test_alias_first_configured(self):
        self.save(base={**self.config, 'aliases': {'first': 'example/project', 'short': 'example/project'}})
        self.m.configure(self.root)
        self.assertEqual(self.m.repo_alias('example/project'), 'first')
        self.assertEqual(self.m.repo_alias('other/repository'), 'repository')

    def test_me_precedence_and_no_default_login(self):
        self.reply({'body': {'total_count': 0, 'items': [], 'incomplete_results': False}})
        self.assertEqual(self.main('--me', 'override-user', '--no-save')[0], 0)
        self.assertTrue(any('override-user' in str(c['args']) for c in self.calls()))
        self.assertFalse(any(c['args'][-1:] == ['user'] for c in self.calls()))

    def test_identity_discovery_and_failure(self):
        self.save(base={'repos': ['example/project']})
        self.reply({'body': {'login': 'discovered-user'}}, {'body': {'total_count': 0, 'items': [], 'incomplete_results': False}})
        self.assertEqual(self.main('--no-save')[0], 0)
        self.assertTrue(any('discovered-user' in str(c['args']) for c in self.calls()))
        self.log.unlink()
        self.reply({'body': {}})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse((self.root / '.morning-last-run').exists())

    def test_complete_sweep_advances_stamp(self):
        self.assertEqual(self.main()[0], 0)
        self.assertTrue((self.root / '.morning-last-run').read_text().endswith('Z'))
        self.assertTrue(all(c['notifier'] == '1' for c in self.calls()))

    def test_unknown_activity_retains_stamp(self):
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.reply({'body': {'errors': [{'message': 'offline'}]}})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')

    def test_budget_exhaustion_checkpoints_only_complete_slices_and_resumes(self):
        # 6 searches per empty slice. Leave enough budget to start, but not finish,
        # the second slice. The first run must not save that partially read slice.
        now = self.m.utc_boundary('2026-01-03T00:05:00Z')
        real_datetime = self.m.dt.datetime

        class Clock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.save(sidecar={'limits': {'queries': 8}})
        with patch.object(self.m.dt, 'datetime', Clock):
            code, out, _ = self.main()
            self.assertEqual(code, 0)
            self.assertIn('budget exhausted', out)
            self.assertIn('Activity coverage unknown from 2026-01-02T00:00:00Z onward', out)
            self.assertIn('the checkpoint target was 2026-01-03T00:00:00Z', out)
            self.assertEqual(stamp.read_text(), '2026-01-02T00:00:00Z\n2026-01-01T00:00:00Z')
            self.assertEqual(len(self.calls()), 8)
            self.assertIn('created:2026-01-01T00:00:00Z..2026-01-01T23:59:59Z', str(self.calls()))

            self.log.unlink()
            # An item whose latest update is in the second slice can still
            # have an older comment. Read comments back to the original floor.
            comment = {'user': {'login': 'commenter'}, 'created_at': '2026-01-01T12:00:00Z'}
            issue = self.issue_item(71)
            self.reply(self.empty_search(), {'body': {'items': [issue], 'total_count': 1,
                       'incomplete_results': False}}, {'body': [comment]}, self.empty_search())
            code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('updated:>=2026-01-02T00:00:00Z', str(self.calls()))
        self.assertIn('since=2026-01-01T00:00:00Z', str(self.calls()))
        self.assertIn('commenter: commented 2026-01-01T12:00:00Z', out)
        self.assertNotIn('Activity coverage unknown', out)
        self.assertEqual(stamp.read_text(), '2026-01-03T00:00:00Z')

    def test_future_saved_checkpoint_is_not_reported_as_complete(self):
        stamp = self.root / '.morning-last-run'
        stamp.write_text('9999-01-01T00:00:00Z')
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            self.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(stamp.read_text(), '9999-01-01T00:00:00Z')
        self.assertFalse(self.calls())

    def test_check_no_save_writes_receipts_not_stamp(self):
        self.assertEqual(self.main('--check', '--no-save')[0], 0)
        self.assertTrue((self.root / 'STATE-DRIFT.md').exists())
        self.assertTrue((self.root / 'STATE-DRIFT-folders.txt').exists())
        self.assertFalse((self.root / '.morning-last-run').exists())
        receipt = (self.root / 'STATE-DRIFT.md').read_text()
        self.assertIn('STATE=', receipt)
        self.assertNotIn('STATE-lines', receipt)

    def test_check_prints_only_the_effective_state_budget(self):
        state = self.root / 'STATE.md'
        state.write_text(state.read_text() + ' word' * 1601)
        for overlay, args, limit in (('', (), 1600), ('STATE budget: 120 words.', (), 120),
                                     ('STATE budget: 120 words.', ('--state-words', '240'), 240)):
            with self.subTest(overlay=overlay, args=args):
                (self.root / 'COORDINATION.md').write_text(overlay)
                self.assertEqual(self.main('--check', '--no-save', *args)[0], 0)
                receipt = (self.root / 'STATE-DRIFT.md').read_text()
                self.assertEqual(re.findall(r'STATE=\d+/(\d+)!', receipt), [str(limit)])
                self.assertNotIn('1,600 words', receipt)

    def test_nonpositive_budget_leaves_receipt_untouched(self):
        path = self.root / 'STATE-DRIFT.md'
        path.write_text('previous')
        for value in ('0', '-1'):
            with self.subTest(value=value), self.assertRaises(SystemExit) as caught, \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                self.m.main(['--root', str(self.root), '--check', '--state-words', value])
            self.assertEqual(caught.exception.code, 2)
            self.assertIn('--state-words must be positive', err.getvalue())
        self.assertEqual(path.read_text(), 'previous')
        self.assertEqual(self.calls(), [])

    def test_missing_state_keeps_old_receipt(self):
        path = self.root / 'STATE-DRIFT.md'
        path.write_text('previous')
        (self.root / 'STATE.md').unlink()
        self.assertEqual(self.main('--check')[0], 1)
        self.assertEqual(path.read_text(), 'previous')

    def test_absent_collectors_are_not_checked(self):
        self.save(sidecar={})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('not checked', out.lower())
        self.assertTrue((self.root / '.morning-last-run').exists())

    def test_atomic_failure_preserves_previous_file(self):
        path = self.root / 'previous'
        path.write_text('old')
        with patch.object(self.m.os, 'replace', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                self.m.atomic_write(path, 'new')
        self.assertEqual(path.read_text(), 'old')
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if 'previous' in p.name), ['previous'])

    def test_short_page_next_link_is_not_final(self):
        url = 'https://api.github.com/notifications?page=2&per_page=100'
        self.reply({'body': [{'n': 1}], 'headers': {'Link': '<'+url+'>; rel="next"'}}, {'body': [{'n': 2}]})
        client = self.m.GitHub()
        self.assertEqual(client.pages('notifications', since='2026-01-01'), [{'n': 1}, {'n': 2}])
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertIn(url, calls[1]['args'])
        self.assertNotIn('-f', calls[1]['args'])
        self.assertNotIn('--paginate', str(calls))

    def test_untrusted_next_url_is_unknown(self):
        self.reply({'body': [], 'headers': {'Link': '<https://other.invalid/private>; rel="next"'}})
        client = self.m.GitHub()
        self.assertIsNone(client.pages('notifications'))
        self.assertTrue(client.activity_failures)
        self.assertEqual(len(self.calls()), 1)

    def test_late_page_error_discards_partial_coverage(self):
        self.reply({'body': [1], 'headers': {'Link': '<https://api.github.com/items?page=2>; rel="next"'}}, {'raw': '{bad'})
        client = self.m.GitHub()
        self.assertIsNone(client.pages('items'))
        self.assertTrue(client.activity_failures)

    def test_count_bound_stops_all_requests(self):
        self.reply({'body': {'total_count': 0, 'items': [], 'incomplete_results': False}})
        self.save(sidecar={'limits': {'queries': 1}})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn('budget', out.lower())
        self.assertFalse((self.root / '.morning-last-run').exists())

    def test_monotonic_deadline_stops_requests(self):
        now = [0.0]
        budget = self.m.Budget(clock=lambda: now[0])
        self.assertTrue(budget.request())
        now[0] = 296
        self.assertFalse(budget.request())

    def test_timeout_and_capture_overflow_are_unknown(self):
        for reply in ({'sleep': 2}, {'raw': 'x' * (16 * 1024 * 1024 + 1)}):
            with self.subTest(reply=list(reply)):
                self.reply(reply)
                with self.assertRaises(self.m.ObservationError):
                    self.m.run_read(['gh', 'api', 'user'], timeout=.1 if 'sleep' in reply else 5,
                                    budget=self.m.Budget())

    def test_large_valid_page_above_two_mib(self):
        body = [{'body': 'x' * (3 * 1024 * 1024)}]
        self.reply({'body': body})
        self.assertEqual(self.m.GitHub().pages('items'), body)

    def test_unknown_check_states_are_not_green(self):
        self.assertEqual(self.m.checks_summary([{'state': 'STALE'}]), 'unknown')
        self.assertEqual(self.m.checks_summary([{'conclusion': 'SUCCESS'}]), 'green')
        self.assertEqual(self.m.checks_summary([]), 'none')

    def test_hostile_text_has_no_terminal_controls_or_markdown_injection(self):
        value = self.m.safe_text('title\x1b[2J\n## forged | <tag>')
        self.assertNotIn('\x1b', value)
        self.assertNotIn('\n', value)
        self.assertNotIn('<tag>', value)

    def pr_reply(self, checks=(), *, truncated=False, head=None):
        oid = 'a' * 40
        return {'body': {'data': {'repository': {'pullRequest': {
            'state': 'OPEN', 'isDraft': False, 'headRefOid': head or oid,
            'reviewDecision': None, 'mergeStateStatus': 'CLEAN',
            'url': 'https://github.com/example/project/pull/1',
            'commits': {'nodes': [{'commit': {'oid': oid, 'statusCheckRollup': {
                'contexts': {'nodes': list(checks), 'pageInfo': {'hasNextPage': truncated}}}}}]}}}}}}

    def test_pr_metadata_shape_parity_and_context_truncation(self):
        checks = [dict(__typename='CheckRun', conclusion='FAILURE', status='COMPLETED',
                       completedAt='2026-01-01T00:00:00Z', createdAt='2026-01-01T00:00:00Z',
                       checkSuite={'commit': {'oid': 'a' * 40}})]
        self.reply(self.pr_reply(checks))
        data = self.m.GitHub().pr('example/project', 1)
        self.assertEqual(self.m.checks_summary(data['statusCheckRollup']), 'red')
        self.assertEqual(self.m.red_age(data['statusCheckRollup'], self.m.dt.datetime(2026, 1, 2, tzinfo=self.m.dt.timezone.utc)), '24h')
        for response in (self.pr_reply(checks, truncated=True), self.pr_reply(checks, head='b' * 40), self.pr_reply([{'__typename': 'StatusContext', 'state': 'STALE', 'commit': {'oid': 'a' * 40}}])):
            self.reply(response)
            client = self.m.GitHub()
            self.assertIsNone(client.pr('example/project', 1))
            self.assertTrue(client.activity_failures)

    def reference_window(self, fail_first=False):
        item = self.issue_item(7)
        item['pull_request'] = {}
        merge = {'body': {'title':'Merge', 'body':'Refs '+ ' '.join('#'+str(n) for n in range(1,28)),
                         'merged_at':'2026-01-02T00:00:00Z', 'merged_by':{'login':'merger-user','type':'User'}}}
        issues: list[dict[str, object]] = [{'body':{**self.issue_item(n),'state':'open'}} for n in range(1,26)]
        if fail_first:
            issues[0] = {'exit':1,'stderr':'gh: Not Found (HTTP 404)'}
        self.log.write_text('')
        self.reply(*([self.empty_search()] * 3),
            {'body': {'total_count':1,'items':[item],'incomplete_results':False}}, merge,
            self.empty_search(), self.empty_search(), *issues)

    def test_referenced_issue_cap_lists_rest_and_allows_stamp_advance(self):
        stamp = self.root/'.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.reference_window()
        code, out, _ = self.main()
        self.assertEqual(code,0)
        self.assertNotEqual(stamp.read_text(),'2026-01-01T00:00Z')
        self.assertIn('2 references not checked',out)
        self.assertIn('example/project#26',out)
        self.assertIn('example/project#27',out)
        self.assertNotIn('Last-run stamp unchanged',out)

    def test_referenced_issue_read_failure_still_keeps_stamp(self):
        stamp = self.root/'.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.reference_window(fail_first=True)
        code, out, _ = self.main()
        self.assertEqual(code,0)
        self.assertEqual(stamp.read_text(),'2026-01-01T00:00Z')
        self.assertIn('not found',out.lower())

    def test_only_referenced_issue_budget_skips_are_nonfatal(self):
        for watch in (False,True):
            with self.subTest(watch=watch):
                self.save(base={**self.config,'watch':[['example/project',999]] if watch else []}, sidecar={'limits':{'queries':8}})
                stamp = self.root/'.morning-last-run'
                stamp.write_text('2026-01-01T00:00Z')
                self.reference_window()
                code, out, _ = self.main()
                self.assertEqual(code,0)
                self.assertIn('26 references not checked',out)
                self.assertEqual(stamp.read_text()=='2026-01-01T00:00Z',watch)

    def test_checkrun_query_uses_supported_graphql_fields(self):
        self.reply(self.pr_reply())
        self.assertIsNotNone(self.m.GitHub().pr('example/project', 1))
        query = next(arg for arg in self.calls()[0]['args'] if arg.startswith('query='))
        fragment = query.split('... on CheckRun {', 1)[1].split('... on StatusContext', 1)[0]
        self.assertIn('completedAt', fragment)
        self.assertNotIn('createdAt', fragment)

    def test_receipt_publication_failure_is_nonzero(self):
        with patch.object(self.m, 'atomic_write', side_effect=OSError('failure')):
            self.assertEqual(self.main('--check')[0], 1)

    def assert_failed_reason(self, stderr, classification):
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.reply({'exit': 1, 'stderr': stderr})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn(classification, out.lower())
        self.assertIn('unknown', out.lower())
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')
        return out

    def test_failed_query_classifies_rate_and_secondary_rate_limits(self):
        for reason in ('gh: API rate limit exceeded (HTTP 429)', 'gh: exceeded a secondary rate limit (HTTP 403)'):
            with self.subTest(reason=reason):
                out = self.assert_failed_reason(reason, 'rate limit')
                self.assertIn('rate limit', out)

    def test_failed_query_classifies_authentication(self):
        out = self.assert_failed_reason('gh: keyring lookup: Bad credentials (HTTP 401)', 'authentication')
        self.assertIn('keyring lookup', out)

    def test_failed_query_classifies_not_found(self):
        out = self.assert_failed_reason('gh: Not Found (HTTP 404)', 'not found')
        self.assertIn('HTTP 404', out)

    def test_failed_query_classifies_timeout(self):
        out = self.assert_failed_reason('gh: request timed out while reading response', 'timeout')
        self.assertIn('timed out', out)

    def test_failed_query_reason_is_first_line_bounded_and_redacted(self):
        first = (chr(27)+'[31mgh: Bad credentials (HTTP 401) token=EXAMPLE_TOKEN password="two fake words" '
                 '"api_key":"FAKE_JSON" Bearer ghp_TEST_ONLY https://user:fake@example.test/path?secret=EXAMPLE_QUERY')
        for reason in (first+'\nSECOND_LINE_PRIVATE', first+' padding'*100,
                       'gh: authentication failed password="'+'TWO WORDS '*600+'"',
                       'gh: authentication failed with '+'X'*100,
                       'gh: authentication failed ghp_TEST_ONLY',
                       'gh: authentication failed eyJFAKEHEADER0.eyJFAKEPAYLOAD0.eyJFAKESIGNATURE0'):
            with self.subTest(long=len(reason)>512):
                self.reply({'exit':1, 'stderr':reason})
                client = self.m.GitHub()
                self.assertIsNone(client.gh('api','user'))
                message = client.failures[0][1]
                for forbidden in ('EXAMPLE_TOKEN','two fake words','FAKE_JSON','ghp_TEST_ONLY','EXAMPLE_QUERY','SECOND_LINE_PRIVATE','https://',chr(27),'TWO WORDS','X'*100,'eyJFAKE','EXAMPLE','FAKE','TEST'):
                    self.assertNotIn(forbidden,message)
                self.assertIn('authentication',message)
                self.assertLess(len(message),512)

    def test_failed_query_drops_complete_credential_values_and_suffixes(self):
        cases = (
            ('GITHUB_CLIENT_SECRET=FAKE-prefixed-secret', 'FAKE-prefixed-secret'),
            ('Cookie: sid=FAKE-first-cookie; session=FAKE-second-cookie', 'FAKE-second-cookie'),
            (json.dumps({'password':'FAKE-first-part"FAKE-escaped-suffix'}), 'FAKE-escaped-suffix'))
        for tail, secret in cases:
            with self.subTest(secret=secret):
                out = self.assert_failed_reason('gh: authentication failed '+tail, 'authentication')
                self.assertNotIn(secret, out)

    def test_http_and_graphql_errors_are_unknown_without_stderr_leak(self):
        for response in ({'exit': 1, 'stderr': 'sensitive-response'}, {'body': {'errors': [{'message': 'sensitive-response'}]}}, {'raw': '{bad'}, {'body': None}):
            self.reply(response)
            client = self.m.GitHub()
            data = client.gh('api', 'user')
            self.assertIsNone(data)
            self.assertTrue(client.activity_failures)
            self.assertNotIn('sensitive-response', str(client.failures))

    def test_nonfinal_notification_url_has_no_duplicate_query_fields(self):
        self.reply({'body': [], 'headers': {'Link': '<https://api.github.com/notifications?page=2>; rel="next"'}}, {'body': []})
        self.m.GitHub().pages('notifications', all='true', since='2026-01-01')
        self.assertEqual(self.calls()[-1]['args'], ['api', '-X', 'GET', 'https://api.github.com/notifications?page=2', '--include'])

    def test_timeout_kills_descendant_holding_pipe(self):
        if not hasattr(os, 'fork'):
            self.skipTest('POSIX process groups')
        pid_file = self.root / 'pid'
        # A shell starts the descendant within milliseconds, well inside the
        # timeout under test; interpreter startup could not reliably fit.
        with self.assertRaises(self.m.ObservationError):
            self.m.run_read(['/bin/sh', '-c', 'sleep 10 & printf %s "$!" >"$1"', 'sh', str(pid_file)],
                            timeout=.2, budget=self.m.Budget())
        child = int(pid_file.read_text())
        proc = pathlib.Path(f'/proc/{child}/stat')
        deadline = time.monotonic() + 1
        while proc.exists() and proc.read_text().split()[2] not in ('Z', 'X') and time.monotonic() < deadline:
            time.sleep(.005)
        if proc.exists():
            self.assertIn(proc.read_text().split()[2], ('Z', 'X'))

    def test_base_key_vocabulary_includes_legacy_observation_extension(self):
        self.assertEqual(self.m.BASE_KEYS, {'repos', 'ours', 'own_only', 'watch', 'aliases', 'notifications',
            'internal_tracker', 'me', 'record_files', 'shared_root', 'decision_prefix', 'lane_prefix',
            'legacy_lane_prefixes', 'tracked_series'})

    def test_activity_window_and_no_save_are_compatible(self):
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.assertEqual(self.main('--since', '2026-02-01T00:00Z', '--no-save')[0], 0)
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')
        self.assertIn('2026-02-01T00:00:00Z', str(self.calls()))

    def issue_item(self, number, repo='example/project'):
        return dict(repository_url=f'https://api.github.com/repos/{repo}', number=number,
                    html_url=f'https://github.com/{repo}/issues/{number}', title='Example',
                    user={'login': 'other-user'}, created_at='2026-01-02T00:00:00Z')

    def test_updated_issue_comments_count_toward_global_budget(self):
        self.save(base={**self.config, 'ours': ['example/project']})
        self.m.configure(self.root)
        client = self.m.GitHub(self.m.Budget(queries=1))
        client.search = lambda query, host=None: [self.issue_item(1), self.issue_item(2)] if 'is:issue updated:' in query else []
        self.reply({'body': []})
        report = self.m.sweep(client, '2026-01-01T00:00:00Z', 'example-user')
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(client.budget.request_count, 1)
        self.assertTrue(client.activity_failures)
        section = report.split('## New human comments on existing issues in our repos')[1].split('\n## ')[0]
        self.assertIn('unknown', section)

    def test_enterprise_tracker_comments_count_toward_global_budget(self):
        self.save(base={**self.config, 'internal_tracker': True}, sidecar={
            'internal_tracker_source': {'host': 'git.example.test', 'repo': 'example/tracker'}})
        self.m.configure(self.root)
        client = self.m.GitHub(self.m.Budget(queries=2))
        client.search = lambda query, host=None: [self.issue_item(1, 'example/tracker'), self.issue_item(2, 'example/tracker')] if host else []
        self.reply({'body': {'login': 'internal-user'}}, {'body': []})
        report = self.m.sweep(client, '2026-01-01T00:00:00Z', 'example-user')
        self.assertEqual(len(self.calls()), 2)
        self.assertTrue(client.activity_failures)
        self.assertIn('comments unknown', report)

    def test_old_folders_use_lowercase_observed_prefixes(self):
        self.save(base={**self.config, 'lane_prefix': 'F', 'legacy_lane_prefixes': ['Z', 'old-w']})
        self.m.configure(self.root)
        for name in ('f1-output', 'f3', 'z1-output', 'old-w1-output', 'w1-output',
                     'f2-output', 'fleet', 'f12draft', 'x1-output'):
            folder = self.root / name
            folder.mkdir()
            os.utime(folder, (time.time() - 15 * 86400,) * 2)
        for number in range(101):
            (self.root / f'f{number}.md').touch()
        rows = self.m.old_folders('See f2-output.', self.m.dt.datetime.now(self.m.dt.timezone.utc), self.m.Budget())
        self.assertEqual([name for name, _ in rows], ['f1-output', 'f3', 'old-w1-output', 'w1-output', 'z1-output'])

    def test_old_folder_walk_failure_is_unknown(self):
        self.m.configure(self.root)
        folder = self.root / 'w1-output'
        folder.mkdir()
        old = time.time() - 15 * 86400
        os.utime(folder, (old, old))
        with patch.object(self.m.os, 'walk', return_value=iter([(str(folder), [], ['missing'])])):
            with self.assertRaises(self.m.ObservationError):
                self.m.old_folders('', self.m.dt.datetime.now(self.m.dt.timezone.utc), self.m.Budget())

    def empty_search(self):
        return {'body': {'total_count': 0, 'items': [], 'incomplete_results': False}}

    def test_partially_malformed_link_does_not_advance_stamp(self):
        self.save(base={**self.config, 'notifications': True})
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        self.reply(*([self.empty_search()] * 6),
            {'body': [], 'headers': {'Link': '<https://api.github.com/notifications?page=2>; rel="next"'}},
            {'body': [], 'headers': {'Link': '<https://api.github.com/notifications?page=1>; rel="prev", <https://api.github.com/notifications?page=3>; rel="nex'}})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')
        self.assertEqual(len(self.calls()), 8)

    def test_null_context_connection_does_not_advance_stamp(self):
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        item = self.issue_item(1)
        item['pull_request'] = {}
        pr = self.pr_reply()
        pr['body']['data']['repository']['pullRequest']['commits']['nodes'][0]['commit']['statusCheckRollup']['contexts'] = None
        threads = {'body': {'data': {'repository': {'pullRequest': {'reviewThreads': {
            'nodes': [], 'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}}
        self.reply(*([self.empty_search()] * 5),
            {'body': {'total_count': 1, 'items': [item], 'incomplete_results': False}}, pr, threads, {'body': []})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')
        self.assertNotIn('none, clean', out)

    def test_missing_internal_identity_does_not_advance_stamp(self):
        self.save(base={**self.config, 'internal_tracker': True}, sidecar={
            'internal_tracker_source': {'host': 'git.example.test', 'repo': 'example/tracker'}})
        stamp = self.root / '.morning-last-run'
        stamp.write_text('2026-01-01T00:00Z')
        item = self.issue_item(1, 'example/tracker')
        self.reply(*([self.empty_search()] * 6),
            {'body': {'total_count': 1, 'items': [item], 'incomplete_results': False}}, {'body': {}}, {'body': []})
        code, out, _ = self.main()
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertEqual(stamp.read_text(), '2026-01-01T00:00Z')

    def test_check_identity_failure_publishes_unknown_receipt(self):
        self.save(base={'repos': ['example/project']})
        self.reply({'body': {}})
        code, out, _ = self.main('--check')
        self.assertEqual(code, 0)
        path = self.root / 'STATE-DRIFT.md'
        self.assertTrue(path.exists())
        self.assertIn('unknown', path.read_text().lower())
        self.assertEqual(len(self.calls()), 1)
        self.assertNotIn('author:None', str(self.calls()))

    def test_check_malformed_data_is_nonzero_and_preserves_receipt(self):
        path = self.root / 'STATE-DRIFT.md'
        path.write_text('previous receipt')
        self.reply({'body': {'total_count': 1, 'items': [{}], 'incomplete_results': False}})
        code, out, _ = self.main('--check')
        self.assertEqual(code, 1)
        self.assertIn('unknown', out.lower())
        self.assertEqual(path.read_text(), 'previous receipt')

    def test_space_separated_since_is_canonical_not_search_free_text(self):
        code, out, _ = self.main('--since', '2026-01-01 09:00', '--no-save')
        self.assertEqual(code, 0)
        query_args = [arg for call in self.calls() for arg in call['args'] if arg.startswith('q=') and 'updated:' in arg]
        self.assertTrue(query_args)
        self.assertIn('2026-01-01T09:00:00Z', query_args[0])
        self.assertFalse(any('09:00 ' in arg or '01-01 09:' in arg for arg in query_args))

    def test_null_api_user_is_reported_without_traceback(self):
        item = self.issue_item(1)
        item['user'] = None
        item['pull_request'] = {}
        self.save(base={**self.config, 'own_only': ['example/project']})
        self.reply(*([self.empty_search()] * 4), {'body': {'total_count': 1, 'items': [item], 'incomplete_results': False}})
        try:
            code, out, _ = self.main()
        except AttributeError:
            self.fail('malformed external user escaped the normal unknown path')
        self.assertEqual(code, 0)
        self.assertIn('unknown', out.lower())
        self.assertFalse((self.root / '.morning-last-run').exists())

    def test_summary_url_and_notification_fields_are_sanitized(self):
        activity = self.m.Activity(self.m.GitHub(), '2026-01-01', 'example-user')
        item = self.issue_item(1)
        item['html_url'] = 'https://github.com/example/project/issues/1\x1b[2J'
        activity.record(item, {'login': 'other-user'}, 'opened', '2026-01-02T00:00:00Z', 1)
        self.assertNotIn('\x1b', activity.summary([]))
        self.save(base={**self.config, 'notifications': True})
        self.reply(*([self.empty_search()] * 6), {'body': [{'repository': {'full_name': 'other\x1b[2J/project'},
            'reason': 'subscribed\n##forged', 'subject': {'title': 'Title', 'url': 'javascript:example'}}]})
        code, out, _ = self.main('--no-save')
        self.assertEqual(code, 0)
        self.assertNotIn('\x1b', out)
        self.assertNotIn('\n##forged', out)
        self.assertNotIn('javascript:', out)

    def test_tracked_series_input_failure_keeps_stamp(self):
        self.save(base={**self.config, 'tracked_series': [{'repo': 'example/project', 'title': 'Review', 'tracker': 'missing.csv'}]})
        self.assertEqual(self.main()[0], 0)
        self.assertFalse((self.root / '.morning-last-run').exists())


if __name__ == '__main__':
    unittest.main()
