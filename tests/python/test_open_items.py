"""OPEN-ITEMS.json contract and coordinator view, without live sources."""
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts'
sys.path.insert(0, str(SCRIPTS))
import coordinator
import open_items as ledger
sys.path.pop(0)

PR = {'repo': 'Example/Project', 'number': 42, 'head': 'a' * 40}
TASK = {'project': 'example', 'number': 7, 'host': 'worker'}
GATE = {'task': TASK, 'card_hash': 'b' * 64}
DEP = {'waiting': TASK, 'requires': {'kind': 'merged_pr', 'repo': 'example/tool', 'number': 3}}


def item(item_id, kind='pr', subject=PR, **extra):
    return dict(id=item_id, kind=kind, subject=subject, actor='owner', action='check evidence', **extra)


def document(*items, version=1):
    return json.dumps({'version': version, 'items': items}).encode()


class OpenItemsTests(unittest.TestCase):
    def test_contract_rejects_malformed_input(self):
        invalid = (
            (document(version=True), 'version'), (document(version=3), 'version'),
            (b'{"version":1,"items":{},"items":[]}', 'duplicate JSON'),
            (b'{"version":1,"items":{}}', 'items must be an array'),
            (document(item('bad id')), 'invalid id'),
            (document(item('p', 'command', {})), 'invalid item kind'),
            (document(item('p', subject={**PR, 'number': True})), 'positive integer'),
            (document(item('p', subject={**PR, 'repo': 'example/..'})), 'invalid repo'),
            (document(item('p', subject={**PR, 'head': 'a' * 39})), 'invalid head'),
            (document(item('p', 'gate', {**GATE, 'card_hash': 'a' * 40})), 'invalid card_hash'),
            (document(item('p', 'gate', {**GATE, 'task': {**TASK, 'host': '../x'}})), 'invalid host'),
            (document(item('p', 'dependency', {**DEP, 'requires': {'kind': 'lane_idle'}})), 'prerequisite kind'),
            (document(item('p', command='anything')), 'expected fields'),
            (document(item('p', not_before='invalid')), 'invalid not_before'),
            (document(item('p', not_before='2026-02-30T12:00:00Z')), 'item 1:'),
        )
        for raw, error in invalid:
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, error):
                ledger.parse(raw)

    def test_duplicates_use_stable_targets_and_exact_card_hashes(self):
        for first, second, error in (
            (item('same'), item('same', 'gate', GATE), 'duplicate id'),
            (item('p'), item('q', subject={**PR, 'repo': PR['repo'].lower(), 'head': 'c' * 64}), 'duplicate subject'),
            (item('g', 'gate', GATE), item('h', 'gate', GATE), 'duplicate subject'),
            (item('d', 'dependency', DEP), item('e', 'dependency', DEP), 'duplicate subject'),
        ):
            with self.subTest(error=error, kind=first['kind']), self.assertRaisesRegex(ValueError, error):
                ledger.parse(document(first, second))
        replacement = item('h', 'gate', {**GATE, 'card_hash': 'c' * 64})
        self.assertEqual(len(ledger.parse(document(item('g', 'gate', GATE), replacement))), 2)

    def test_task_outcome_keeps_the_prerequisite_separate_from_the_waiting_task(self):
        requires = {'kind': 'accepted_task_outcome', 'task': {'project': 'example', 'number': 8}}
        [row] = ledger.parse(document(item('d', 'dependency', {**DEP, 'requires': requires})))
        self.assertEqual(row.subject, ledger.Dependency(ledger.Task('example', 7, 'worker'),
                                                        (ledger.Task('example', 8, None),)))

    def test_live_view_batches_pr_and_gate_reads_and_keeps_unknown_visible(self):
        outcome = {**DEP, 'requires': {'kind': 'accepted_outcome', 'id': 'trial'}}
        parked = '2030-01-01T12:00:00Z'
        same_pr = {'kind': 'merged_pr', 'repo': PR['repo'], 'number': PR['number']}
        raw = document(item('d', 'dependency', outcome), item('c', 'dependency', {**DEP, 'requires': same_pr}),
                       item('b', 'gate', GATE, not_before=parked, topic='release'), item('a'),
                       item('e', 'gate', {**GATE, 'card_hash': 'c' * 64}))
        status = dict(stale=False, rows=[dict(lane='example-7', attention='decision', card={'sha256': 'c'*64})])
        merged = dict(state='MERGED', isInMergeQueue=False, headRefOid=PR['head'])
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'OPEN-ITEMS.json'
            path.write_bytes(raw)
            output = io.StringIO()
            with (contextlib.redirect_stdout(output), mock.patch.object(ledger.asks, 'live_pr', return_value=merged) as pr,
                  mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess(
                      [], 0, json.dumps(status))) as lane):
                self.assertEqual(ledger.view(path.parent), 1)
            pr.assert_called_once_with('example/project', 42, timeout=ledger.asks.TIMEOUT)
            self.assertEqual(lane.call_count, 1)
            self.assertEqual(lane.call_args.args[0], ['lane', '--host', 'worker', 'status', 'example', '--json'])
            header, *rows = output.getvalue().splitlines()
            self.assertRegex(header, r'^Open items: 5 \(observed .*Z\)$')
            self.assertEqual([row.split(' — ')[0] for row in rows],
                             ['a: resolved candidate', 'b: attention', 'c: resolved candidate', 'd: unknown', 'e: open'])
            self.assertIn(f'next: owner: check evidence [topic: release] [not before: {parked}]', rows[1])
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_cli_distinguishes_missing_empty_unknown_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'OPEN-ITEMS.json'
            for raw, code, output in ((None, 1, 'OPEN-ITEMS.json'), (document(), 0, 'ledger is empty (last written 2026-01-01T00:00:00Z)'),
                                      (document(item('d', 'dependency', {**DEP, 'requires':
                                          {'kind': 'accepted_outcome', 'id': 'trial'}})), 1, 'd: unknown'),
                                      (document(item('p'), item('q', 'bad', {})), 1, 'item 2: invalid item kind'),
                                      (b'\xff', 1, 'OPEN-ITEMS.json')):
                with self.subTest(raw=raw):
                    if raw is not None:
                        path.write_bytes(raw)
                        os.utime(path, (1767225600, 1767225600))
                    result = subprocess.run([sys.executable, str(SCRIPTS / 'coordinator.py'),
                                             'open-items', '--root', tmp], capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertIn(output, result.stdout + result.stderr)
                    if result.stderr:
                        self.assertEqual(result.stdout, '')

    def test_reload_after_compaction_rechecks_the_full_active_set(self):
        parked = '2030-01-01T12:00:00Z'
        old_hash, new_hash = GATE['card_hash'], 'c' * 64
        unavailable_pr = {**PR, 'number': 43}
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'OPEN-ITEMS.json'
            queue = item('queue')
            offline = item('offline', subject=unavailable_pr, not_before=parked)
            replaced = item('old-card', 'gate', GATE)
            pending = item('new-card', 'gate', {**GATE, 'card_hash': new_hash})
            queued = dict(state='OPEN', headRefOid=PR['head'], isInMergeQueue=True)

            def pull(repo, number, **kwargs):
                if number == 43:
                    raise ledger.asks.ReadError('offline')
                return queued

            def status(card_hash):
                return subprocess.CompletedProcess([], 0, json.dumps(dict(stale=False, rows=[
                    dict(lane='example-7', attention='decision', card={'sha256': card_hash})])))

            args = ['open-items', '--root', tmp]
            with (mock.patch.dict(sys.modules, {'open_items': ledger}),
                  mock.patch.object(ledger.asks, 'live_pr', side_effect=pull) as pr,
                  mock.patch.object(subprocess, 'run', side_effect=[status(old_hash), status(new_hash)]) as lane):
                path.write_bytes(document(queue, replaced))
                with contextlib.redirect_stdout(io.StringIO()) as before:
                    self.assertEqual(coordinator.main(args), 0)
                self.assertIn('old-card: open', before.getvalue())

                # First summarized turn: the previous view isn't an input to the new one.
                raw = document(queue, replaced, pending, offline)
                path.write_bytes(raw)
                with contextlib.redirect_stdout(io.StringIO()) as after:
                    self.assertEqual(coordinator.main(args), 1)
                lines = after.getvalue().splitlines()
                self.assertIn('Open items: 4', lines[0])
                self.assertEqual([line.split(' — ')[0] for line in lines[1:]],
                                 ['new-card: open', 'offline: unknown', 'old-card: attention', 'queue: open'])
                self.assertIn('matching question is pending', lines[1])
                self.assertIn(f'not before: {parked}', lines[2])
                self.assertIn('current card hash differs', lines[3])
                self.assertIn('in the merge queue', lines[4])
                self.assertEqual(pr.call_count, 3)
                self.assertEqual(lane.call_count, 2)
                self.assertEqual(path.read_bytes(), raw)

    def test_changed_ledger_invalidates_the_entire_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path, replacement = root / 'OPEN-ITEMS.json', root / 'staged'
            raw = document(item('p'))
            path.write_bytes(raw)
            replacement.write_bytes(raw)
            info = path.stat()
            os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))

            def replace(*args, **kwargs):
                replacement.replace(path)
                return dict(state='MERGED', headRefOid=PR['head'], isInMergeQueue=False)

            with (mock.patch.object(ledger.asks, 'live_pr', side_effect=replace),
                  contextlib.redirect_stdout(io.StringIO()) as stdout,
                  contextlib.redirect_stderr(io.StringIO()) as stderr):
                self.assertEqual(ledger.view(root), 1)
            self.assertEqual(stdout.getvalue(), '')
            self.assertIn('ledger changed during the check', stderr.getvalue())

    def test_light_read_validates_actual_forge_evidence(self):
        ref = ledger.PullRequest(ledger.PR('example/project', 42), PR['head'])
        changed = dict(state='OPEN', headRefOid='b' * 40, isInMergeQueue=True)
        good = {'data': {'repository': {'pullRequest': changed}}}
        for data, expected in ((good, 'attention'), ({**good, 'errors': [{}]}, 'unknown'),
                               ({'data': {'repository': {'pullRequest': {'state': 'OPEN'}}}}, 'unknown'),
                               (ledger.asks.ReadError('offline'), 'unknown')):
            with self.subTest(data=data), mock.patch.object(ledger.asks, 'gh', side_effect=[data]) as gh:
                result = ledger.Readers(pathlib.Path('.'), None).check_pr(ref)
                self.assertEqual(result.status, expected)
                if expected == 'attention':
                    self.assertIn('head changed', result.detail)
                command = gh.call_args.args[0]
                self.assertIn('isInMergeQueue', command[3])
                self.assertIn('reviewThreads', command[3])
                self.assertIn('statusCheckRollup', command[3])
                self.assertNotIn('comments', command[3])

    def test_gate_needs_an_exact_confirmed_receipt_not_just_a_status_note(self):
        ref = ledger.Gate(ledger.Task('example', 7, None), GATE['card_hash'])
        status = dict(stale=False, rows=[dict(lane='example-7', state='working',
                                            answers=[{'id': 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'}])])
        sent = dict(lane='example-7', stage='Sent', card_sha256=ref.card_hash)
        for receipt, expected in ((sent, 'resolved candidate'), ({**sent, 'stage': 'Sending'}, 'unknown'),
                                  ({**sent, 'card_sha256': 'c' * 64}, 'unknown')):
            readers = ledger.Readers(pathlib.Path('.'), None)
            with mock.patch.object(readers, 'lane', side_effect=[status, receipt]) as lane:
                self.assertEqual(readers.check_gate(ref).status, expected)
                self.assertEqual(lane.call_args.args[-1], '--lookup')

    def test_named_outcome_uses_recorded_status_not_a_report_or_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'STATE.md').write_text('## Outcomes\n| O1 | Try it | works | Observed | 2026-01-01 |\n'
                                           '## Other\n| O2 | Try it | works | Observed | 2026-01-01 |\n')
            reader = ledger.Readers(root, None)
            waiting = ledger.Task('example', 7, None)
            self.assertEqual(reader.check_dependency(ledger.Dependency(waiting, ('O1',))).status, 'resolved candidate')
            self.assertEqual(reader.check_dependency(ledger.Dependency(waiting, ('O2',))).status, 'unknown')

    def test_routine_checks_present_ledger_and_can_require_a_missing_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'OPEN-ITEMS.json').write_bytes(document())
            args = ['eod', '--root', tmp]
            with (mock.patch.dict(sys.modules, {'open_items': ledger}),
                  mock.patch.object(coordinator, 'open_asks', return_value=([], None)),
                  contextlib.redirect_stdout(io.StringIO()) as stdout,
                  contextlib.redirect_stderr(io.StringIO()) as stderr):
                self.assertEqual(coordinator.main(args), 0)
                self.assertIn('Open items: 0', stdout.getvalue())
                (root / 'OPEN-ITEMS.json').unlink()
                stdout.truncate(0)
                stdout.seek(0)
                self.assertEqual(coordinator.main(args), 0)  # legacy remains the default
                self.assertNotIn('Open-items ledger', stdout.getvalue())
                self.assertEqual(coordinator.main([*args, '--open-items']), 1)
                self.assertIn('OPEN-ITEMS.json', stderr.getvalue())

    def test_watch_reports_queue_exit_on_fixed_tick_without_lane_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'OPEN-ITEMS.json').write_bytes(document(item('queue'), item('gate', 'gate', GATE)))
            now, reads, waits, gates, output = [0], [], [], [], io.StringIO()

            def read_pr(*args, **kwargs):
                reads.append(now[0])
                if 1800 <= now[0] < 2700:
                    raise ledger.asks.ReadError('offline')
                return dict(state='OPEN', headRefOid=PR['head'], isInMergeQueue=now[0] < 800)

            def run(command, **kwargs):
                waits.append((now[0], kwargs['timeout']))
                duration = kwargs['timeout']
                rows = []
                if now[0] == 0:
                    duration = 600
                    rows = [dict(lane='example-7', state='done')]
                now[0] += duration
                return subprocess.CompletedProcess(command, 0, json.dumps(dict(cursor='next', rows=rows)), '')

            def lane_status(*args, **kwargs):
                gates.append(now[0])
                return subprocess.CompletedProcess(args, 0, '{"stale": true}')

            def sleep(seconds):
                now[0] += seconds

            cursor = root / 'cursor'
            cursor.write_text('prior\n')
            args = types.SimpleNamespace(by='sample-coord', max_hours=0.8, open_items_root=root)
            with (mock.patch.dict(sys.modules, {'open_items': ledger}),
                  mock.patch.object(coordinator, 'watch_cursor_path', return_value=cursor),
                  mock.patch.object(ledger.asks, 'live_pr', side_effect=read_pr),
                  mock.patch.object(subprocess, 'run', side_effect=lane_status)):
                coordinator.run_watch(args, clock=lambda: now[0], sleep=sleep, run=run, stdout=output)
            self.assertEqual(reads, [0, 600, 900, 1800, 2700])
            self.assertEqual(gates, [0, 600])
            self.assertEqual(output.getvalue().count('gate: unknown'), 1)
            self.assertTrue(all(duration <= 900 for _, duration in waits))
            self.assertEqual(output.getvalue().count('PR left the merge queue'), 1)
            self.assertIn('last successful check', output.getvalue())

    def test_wake_just_before_tick_gets_one_full_pass_with_normal_budget(self):
        calls, _, output = self.watch_timing(initial_cursor=True, wake_at=899)
        self.assertEqual(calls, [(0, {'budget': 30}), (900, {'queue_only': False, 'budget': 30})])
        self.assertIn('example-7', output)

    def test_slow_initial_cursor_does_not_pause_lane_wait_until_tick(self):
        calls, waits, output = self.watch_timing(initial_cursor=False, wake_at=432)
        self.assertEqual(waits[:3], [(0, False), (430, False), (431, True)])
        self.assertIn((432, {'budget': 30}), calls)
        self.assertIn('example-7', output)

    def watch_timing(self, *, initial_cursor, wake_at):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            now, calls, waits, output = [0], [], [], io.StringIO()
            cursor = root / 'cursor'
            if initial_cursor:
                cursor.write_text('prior\n')

            def run(command, **kwargs):
                before = now[0]
                has_cursor = '--cursor' in command
                waits.append((before, has_cursor))
                if not initial_cursor and before == 0:
                    now[0] += 400
                    return subprocess.CompletedProcess(command, 1, '', 'stale observation')
                ceiling = before + kwargs['timeout']
                rows = []
                if has_cursor and before < wake_at <= ceiling:
                    now[0] = wake_at
                    rows = [dict(lane='example-7', state='done')]
                elif not has_cursor:
                    now[0] += 1
                else:
                    now[0] = ceiling
                return subprocess.CompletedProcess(command, 0, json.dumps(dict(cursor='next', rows=rows)), '')

            def sleep(seconds):
                now[0] += seconds

            args = types.SimpleNamespace(by='sample-coord', max_hours=0.27, open_items_root=root)
            with (mock.patch.object(coordinator, 'watch_cursor_path', return_value=cursor),
                  mock.patch.object(ledger, 'Watch') as watch):
                watch.return_value.poll.side_effect = lambda **kwargs: calls.append((now[0], kwargs))
                coordinator.run_watch(args, clock=lambda: now[0], sleep=sleep, run=run, stdout=output)
            return calls, waits, output.getvalue()
