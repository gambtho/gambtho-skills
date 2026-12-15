"""OPEN-ITEMS.json contract and coordinator view, without live sources."""
import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts'
SPEC = importlib.util.spec_from_file_location('open_items_under_test', SCRIPTS / 'open_items.py')
ledger = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ledger)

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
            (document(version=True), 'version'), (document(version=2), 'version'),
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
                                                        ledger.Task('example', 8, None)))

    def test_view_dispatches_typed_subjects_and_renders_every_result(self):
        outcome = {**DEP, 'requires': {'kind': 'accepted_outcome', 'id': 'trial'}}
        parked = '2030-01-01T12:00:00Z'
        raw = document(item('d', 'dependency', outcome), item('c', 'dependency', DEP),
                       item('b', 'gate', GATE, not_before=parked, topic='release'), item('a'))
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'OPEN-ITEMS.json'
            path.write_bytes(raw)
            output = io.StringIO()
            with (contextlib.redirect_stdout(output),
                  mock.patch.object(ledger, 'check_pr', return_value=ledger.Check('open', 'open PR')) as pr,
                  mock.patch.object(ledger, 'check_gate', return_value=ledger.Check('attention', 'replaced card')) as gate,
                  mock.patch.object(ledger, 'check_dependency', side_effect=[
                      ledger.Check('resolved candidate', 'merged'), ledger.Check('unknown', 'offline')]) as dep):
                self.assertEqual(ledger.view(path.parent), 1)
            pr.assert_called_once_with(ledger.PullRequest(ledger.PR('example/project', 42), PR['head']))
            task = ledger.Task('example', 7, 'worker')
            gate.assert_called_once_with(ledger.Gate(task, GATE['card_hash']))
            self.assertEqual(dep.call_args_list, [mock.call(ledger.Dependency(task, ledger.PR('example/tool', 3))),
                                                 mock.call(ledger.Dependency(task, 'trial'))])
            header, *rows = output.getvalue().splitlines()
            self.assertRegex(header, r'^Open items: 4 \(observed .*Z\)$')
            self.assertEqual([row.split(' — ')[0] for row in rows],
                             ['a: open', 'b: attention', 'c: resolved candidate', 'd: unknown'])
            self.assertIn(f'next: owner: check evidence [topic: release] [not before: {parked}]', rows[1])
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_cli_distinguishes_missing_empty_unknown_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'OPEN-ITEMS.json'
            for raw, code, output in ((None, 1, 'OPEN-ITEMS.json'), (document(), 0, 'Open items: 0'),
                                      (document(item('p')), 1, 'p: unknown'),
                                      (document(item('p'), item('q', 'bad', {})), 1, 'item 2: invalid item kind'),
                                      (b'\xff', 1, 'OPEN-ITEMS.json')):
                with self.subTest(raw=raw):
                    if raw is not None:
                        path.write_bytes(raw)
                    result = subprocess.run([sys.executable, str(SCRIPTS / 'coordinator.py'),
                                             'open-items', '--root', tmp], capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertIn(output, result.stdout + result.stderr)
                    if result.stderr:
                        self.assertEqual(result.stdout, '')

    def test_changed_ledger_invalidates_the_entire_view(self):
        with (mock.patch.object(pathlib.Path, 'read_bytes', side_effect=[document(item('p')), document()]),
              contextlib.redirect_stdout(io.StringIO()) as stdout,
              contextlib.redirect_stderr(io.StringIO()) as stderr):
            self.assertEqual(ledger.view(pathlib.Path('.')), 1)
        self.assertEqual(stdout.getvalue(), '')
        self.assertIn('ledger changed during the check', stderr.getvalue())
