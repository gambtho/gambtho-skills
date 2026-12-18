"""Synthetic coordinator waits for the ledger cutover and PR-state regressions."""
import contextlib
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from test_open_items import DEP, GATE, PR, SCRIPTS, document, item, ledger

sys.path.insert(0, str(SCRIPTS))
import retirement
sys.path.pop(0)

HEAD = PR['head']
TASK = {'project': 'example', 'number': 9}
MERGE = {'kind': 'merged_pr', 'repo': 'example/service', 'number': 1}


def dependency(name, *requires, waiting=None):
    return item(name, 'dependency', {'waiting': waiting or {'kind': 'step', 'id': name}, 'requires': requires})


def manual(evidence):
    return {'kind': 'verified_evidence', 'evidence': evidence}


def owner(key, wait, evidence):
    return item(key, 'owner', {'key': key, 'wait': wait, 'evidence': evidence})


def pull(*, ci='SUCCESS', threads=0, truncated=False, **fields):
    return dict({'state': 'OPEN', 'isInMergeQueue': False, 'headRefOid': HEAD,
                 'isDraft': False, 'mergeable': 'MERGEABLE', 'mergeStateStatus': 'CLEAN', 'reviewDecision': None,
                 'commits': {'nodes': [{'commit': {'oid': HEAD, 'statusCheckRollup': {'state': ci}}}]},
                 'reviewThreads': {'nodes': [{'isResolved': False}] * threads + [{'isResolved': True}],
                                   'pageInfo': {'hasNextPage': truncated}}}, **fields)


class LedgerWaitTests(unittest.TestCase):
    def test_cutover_replays_no_card_waits_and_pr_obligations(self):
        def merge(number):
            return {**MERGE, 'number': number}

        waits = [
            # A design decision without a card.
            (owner('choose-contract', 'decision', 'Selection recorded in the design log'), 'owner decision'),
            # A non-task step behind three merges.
            (dependency('service-window', merge(1), merge(2), merge(3)), 'example/service#3'),
            # A repeat audit depends on a merge and separate rollout evidence.
            (dependency('repeat-audit', merge(2), manual('Rollout confirmed in the change log')), 'verify evidence manually'),
            # The owner types a command only after rollout and another coordinator confirms closure.
            (owner('confirm-refresh', 'command', 'Terminal receipt shows the refresh completed'), 'owner command'),
            (dependency('refresh-after-rollout', manual('Rollout confirmed'), manual('Peer confirms migration closure'),
                        waiting={'kind': 'owner', 'key': 'confirm-refresh'}), 'owner wait confirm-refresh requires all'),
            # A PR waits on two owner trials; neither has a named STATE outcome.
            (owner('desktop-trial', 'try', 'Owner records results from both builds in the trial record'), 'owner try'),
            (dependency('hold-desktop-pr', manual('First build trial passes'), manual('Second build trial passes'),
                        waiting={'kind': 'pr', 'repo': 'example/client', 'number': 20}), 'example/client#20 requires all'),
            # A design first needs an issue draft before the owner sees it.
            (dependency('review-proposal', manual('Issue draft attached to the design record'),
                        waiting={'kind': 'owner', 'key': 'approve-proposal'}), 'Issue draft attached'),
            (owner('approve-proposal', 'decision', 'Owner decision recorded on the drafted issue'), 'owner decision'),
            # An owner decision can be collected by asking someone else and following up.
            (owner('ask-maintainer', 'decision', 'Maintainer response recorded in the decision note'), 'owner decision'),
            # A request from another coordinator needs an explicit reply.
            (owner('reply-to-peer', 'reply', 'Sent reply in the coordinator handoff'), 'owner reply'),
            # Report-only work still needs review, without a PR or gate.
            (owner('review-report', 'decision', 'Acceptance recorded on the report'), 'Acceptance recorded on the report'),
        ]
        # Current PR follow-up is derived from forge evidence, not the free-text action.
        observations = {
            1: (pull(ci='FAILURE'), 'CI failing'),
            2: (pull(state='MERGED'), 'after merge, due'),
            3: (pull(ci='PENDING', threads=1), 'CI running; review threads open: 1'),
            4: (pull(), 'ready for the owner'),
            5: (pull(ci='ERROR'), 'CI failing'),
            6: (pull(ci='EXPECTED'), 'CI running'),
            7: (pull(), 'ready for the owner'),  # Direct merge: not queued, not a blocker.
            8: (pull(state='MERGED'), 'after merge, due'),  # Previously merged, still needs closure.
        }
        for number, (_, expected) in observations.items():
            ref = {'repo': 'example/service' if number != 7 else 'example/direct', 'number': number, 'head': HEAD}
            if number != 7:
                ref['after_merge'] = {'task': {**TASK, 'number': number}, 'actor': 'coordinator', 'action': 'Close task'}
            waits.append((item(f'pr-{number}', subject=ref), expected))

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'OPEN-ITEMS.json'
            raw = document(*(row for row, _ in waits), version=2)
            path.write_bytes(raw)
            output = io.StringIO()
            with (contextlib.redirect_stdout(output), mock.patch.object(ledger.asks, 'live_pr',
                  side_effect=lambda repo, number, **kw: observations[number][0]) as reads):
                self.assertEqual(ledger.view(root), 0)
            self.assertEqual(reads.call_count, len(observations))
            lines = {line.split(':', 1)[0]: line for line in output.getvalue().splitlines()[1:]}
            self.assertEqual(set(lines), {row['id'] for row, _ in waits})
            for row, expected in waits:
                self.assertIn(expected, lines[row['id']])
            self.assertIn('example/service#2: prerequisite PR merged', lines['service-window'])
            self.assertIn('example/service#1: prerequisite PR has not merged', lines['service-window'])
            self.assertIn('after merge: coordinator: Close task', lines['pr-1'])
            self.assertNotIn('recorded action', lines['pr-2'])
            self.assertEqual(path.read_bytes(), raw)

    def test_pr_unknown_never_hides_known_blockers_or_looks_ready(self):
        reader = ledger.Readers(pathlib.Path('.'), None)
        ref = ledger.PullRequest(ledger.PR('example/service', 1), HEAD, ledger.FollowUp(
            ledger.Task('example', 9, None), 'coordinator', 'close'))
        for data, status, detail in (
            (pull(threads=2, truncated=True, ci='FAILURE'), 'unknown', 'CI failing; review threads open: at least 2'),
            (pull(truncated=True), 'unknown', 'review thread coverage incomplete'),
            (pull(reviewThreads={'nodes': [None]}), 'unknown', 'review threads unavailable'),
            (pull(ci=None), 'unknown', 'CI unavailable for this head'),
            (pull(commits={'nodes': [{'commit': {'oid': HEAD, 'statusCheckRollup': None}}]}), 'unknown', 'CI unavailable'),
            (pull(commits={'nodes': [{'commit': {'oid': 'b'*40, 'statusCheckRollup': {'state': 'SUCCESS'}}}]}),
             'unknown', 'CI unavailable'),
            (pull(isDraft=True), 'attention', 'draft'),
            (pull(mergeable='CONFLICTING'), 'attention', 'merge conflict'),
            (pull(mergeStateStatus='BEHIND'), 'attention', 'merge state BEHIND'),
            (pull(mergeStateStatus='HAS_HOOKS'), 'open', 'ready for the owner'),
            (pull(mergeStateStatus='HAS_HOOKS', ci='FAILURE'), 'attention', 'CI failing'),
            (pull(reviewDecision='REVIEW_REQUIRED'), 'attention', 'review decision REVIEW_REQUIRED'),
            (pull(reviewDecision='CHANGES_REQUESTED'), 'attention', 'review decision CHANGES_REQUESTED'),
            (pull(reviewDecision='APPROVED'), 'open', 'ready for the owner'),
            (pull(state='MERGED', headRefOid='b'*40), 'attention', 'head changed'),
            (pull(state='CLOSED'), 'attention', 'closed without merging'),
            (pull(isInMergeQueue=True), 'open', 'in the merge queue'),
        ):
            with self.subTest(status=status, detail=detail), mock.patch.object(reader, 'pull', return_value=data):
                result = reader.check_pr(ref)
                self.assertEqual(result.status, status)
                self.assertIn(detail, result.detail)
                self.assertNotEqual(result.detail, ledger.MERGED)

    def test_all_of_checks_each_prerequisite_and_resolves_only_when_all_are_met(self):
        req = {'kind': 'delivered_gate', **GATE}
        [row] = ledger.parse(document(dependency('try-after-review', MERGE, req,
                                               {'kind': 'accepted_outcome', 'id': 'O1'}), version=2))
        with tempfile.TemporaryDirectory() as tmp:
            reader = ledger.Readers(pathlib.Path(tmp), None)
            (reader.root / 'STATE.md').write_text('## Outcomes\n| O1 | A trial | works | Verified | 2026-01-01 |\n')
            for opened, gate, result in (
                ('MERGED', 'resolved candidate', 'resolved candidate'),
                ('OPEN', 'resolved candidate', 'open'),
                ('CLOSED', 'open', 'attention'),
                ('CLOSED', 'unknown', 'unknown'),
            ):
                with (mock.patch.object(reader, 'pull', return_value={'state': opened}),
                      mock.patch.object(reader, 'check_gate', return_value=ledger.Check(gate, 'gate check'))):
                    checked = reader.check(row)
                    self.assertEqual(checked.status, result)
                    for term in ('example/service#1', 'gate check', 'O1: named outcome recorded as works'):
                        self.assertIn(term, checked.detail)

    def test_normalized_v1_and_v2_and_invalid_v2_subjects(self):
        legacy = document(item('d', 'dependency', DEP))
        converted = dependency('d', DEP['requires'], waiting={'kind': 'task', 'task': DEP['waiting']})
        self.assertEqual(ledger.parse(legacy), ledger.parse(document(converted, version=2)))
        for rows, error in (
            ([dependency('d')], 'nonempty'),
            ([dependency('d', MERGE, {**MERGE, 'repo': 'Example/Service'})], 'duplicate prerequisite'),
            ([dependency('d', MERGE, manual('Review log')),
              dependency('e', manual('Review log'), MERGE, waiting={'kind': 'step', 'id': 'd'})], 'duplicate subject'),
            ([dependency('d', MERGE, waiting={'kind': 'ledger_id', 'id': 'd'})], 'waiting subject kind'),
            ([owner('d', 'execute', 'some receipt')], 'invalid wait'),
            ([owner('d', 'try', '')], 'invalid evidence'),
            ([item('p', subject={**PR, 'after_merge': {'task': TASK}})], 'expected fields'),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                ledger.parse(document(*rows, version=2))

    def test_retirement_keeps_references_from_new_subjects(self):
        raw = document(owner('report', 'decision', 'Use reports/31-REPORT.md'),
                       item('pr', subject={**PR, 'after_merge': {'task': TASK, 'actor': 'coordinator', 'action': 'close'}}),
                       dependency('wait', MERGE, {'kind': 'delivered_gate', **GATE}, manual('See reports/37-REPORT.md'),
                                  waiting={'kind': 'pr', 'repo': 'example/desktop', 'number': 6}), version=2)
        refs = dict(retirement.ledger_references(raw, 'W'))
        for key, terms in (('report', ('reports/31-REPORT.md',)), ('pr', ('W9', 'example/project#42')),
                           ('wait', ('example/desktop#6', 'example/service#1', 'W7', 'reports/37-REPORT.md'))):
            for term in terms:
                self.assertIn(term, refs[f'OPEN-ITEMS.json:{key}'])

    def test_pr_only_watch_does_not_mistake_no_pr_for_empty_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / 'OPEN-ITEMS.json'
            path.write_bytes(document(owner('d', 'decision', 'Review log'), version=2))
            output = io.StringIO()
            watch = ledger.Watch(root, output)
            watch.poll(queue_only=True)
            self.assertIn('0 PR row(s)', output.getvalue())
            self.assertNotIn('ledger is empty', output.getvalue())
            path.write_bytes(document(version=2))
            watch.poll(queue_only=True)
            watch.poll()
            self.assertEqual(output.getvalue().count('ledger is empty (last written'), 1)
            path.write_bytes(document(owner('d', 'decision', 'Review log'), version=2))
            watch.poll(queue_only=True)
            self.assertIn('Ledger is no longer empty (0 PR row(s) checked)', output.getvalue())
            self.assertNotIn('d: open', output.getvalue())
            watch.poll()
            self.assertIn('d: open', output.getvalue())
