"""asks.py: live PR state and every review since the last push, before any ask."""
import json
import pathlib
import sys
import unittest

import test_coordinator as base

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts/asks.py'
HEAD, OLD, BASE = 'b' * 40, 'a' * 40, 'c' * 40


def pr(**fields):
    data = {'url': 'https://github.com/example/project/pull/7', 'state': 'OPEN', 'isDraft': False,
            'mergeable': 'MERGEABLE', 'mergeStateStatus': 'CLEAN', 'isInMergeQueue': False, 'mergedAt': None,
            'headRefOid': HEAD, 'baseRefOid': BASE,
            'commits': {'nodes': [{'commit': {'oid': HEAD, 'committedDate': '2026-11-27T10:00:00Z'}}]},
            'timelineItems': {'nodes': []}, 'reviewThreads': {'nodes': [], 'pageInfo': {'hasNextPage': False}},
            **fields}
    return {'out': json.dumps({'data': {'repository': {'pullRequest': data}}})}


def review(login, state, at, commit, body=''):
    return {'user': {'login': login}, 'state': state, 'submitted_at': at, 'commit_id': commit, 'body': body}


def file_page(nodes, *, changed=None, more=False, head=HEAD):
    return {'data': {'repository': {'pullRequest': {
        'headRefOid': head, 'baseRefOid': BASE, 'changedFiles': len(nodes) if changed is None else changed,
        'files': {'nodes': nodes, 'pageInfo': {'hasNextPage': more, 'endCursor': 'cursor' if more else None}},
    }}}}


class AsksTests(base.Base):
    def asks(self, *args):
        result = base.subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                                     env=self.env(), timeout=60, check=False)
        return result

    def env(self):
        return {**base.os.environ, 'PATH': f'{self.bin}{base.os.pathsep}{base.os.environ["PATH"]}',
                'FAKE_LOG': str(self.log), 'FAKE_RESPONSES': str(self.responses)}

    def respond_pr(self, reviews_pages=([],), file_pages=None, **fields):
        self.respond({'gh api graphql': pr(**fields), 'gh api --paginate': {'out': json.dumps(list(reviews_pages))},
                      'gh api --slurp': file_pages if isinstance(file_pages, dict) else {
                          'out': json.dumps([file_page([])] if file_pages is None else file_pages)}})

    def test_open_mergeable_is_ask(self):
        self.respond_pr()
        result = self.asks('example/project#7')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(result.stdout.startswith('ASK example/project#7: open, MERGEABLE, merge state CLEAN'))

    def test_below_threshold_counts_product_only_across_pages(self):
        files = [{'path': path, 'additions': lines} for path, lines in (
            ('src/feature.py', 149), ('tests/example_test.py', 90),
            ('tests/notes.md', 80), ('tests/vendor/README.md', 70),
        )]
        self.respond_pr(file_pages=[file_page(files[:2], changed=4, more=True), file_page(files[2:], changed=4)])
        result = self.asks('example/project#7', '--json')
        self.assertEqual(result.returncode, 0, result.stdout)
        [row] = json.loads(result.stdout)['rows']
        self.assertEqual(row['size'], dict(product=149, tests=90, docs=80, generated=70))
        self.assertFalse(row['simplification_review_required'])
        self.assertIn('product lines: 149', self.asks('example/project#7').stdout)

    def test_size_counts_each_addition_in_exactly_one_bucket(self):
        groups = {
            'tests': ['tests/lane_coordinator.bats', 'tests/python/pr_snapshot_stable.json', 'test/run.sh',
                      'pkg/tests/run.py', 'pkg/test/run.py', 'src/app_test.go', 'src/app.spec.ts', 'pkg/test_run.py'],
            'docs': ['README.md', 'docs/guide.md', 'tests/README.md'],
            'product': ['bin/dot-install', 'latests/run.sh', 'src/tests.py', 'libexec/testsuite/run.sh',
                        'src/latest_results.py'],
            'generated': ['package-lock.json', 'web/Cargo.lock', 'vendor/lib/a.go', 'go.sum', 'tests/vendor/README.md'],
        }
        # Distinct bits ensure a misfiled path changes the exact total.
        files = [{'path': path, 'additions': 1 << bit}
                 for bit, path in enumerate(path for paths in groups.values() for path in paths)]
        self.respond_pr(file_pages=[file_page(files)])
        [row] = json.loads(self.asks('example/project#7', '--json').stdout)['rows']
        self.assertEqual(row['size'], {kind: sum(f['additions'] for f in files if f['path'] in paths)
                                       for kind, paths in groups.items()})

    def test_at_threshold_requires_verdict_for_this_pr_and_head(self):
        self.respond_pr(file_pages=[file_page([{'path': 'src/feature.py', 'additions': 150}])])
        verdict = 'Keep as is; no simpler option found'
        for subject in (None, f'example/project#7@{OLD}', f'example/project#8@{HEAD}', f'example/other#7@{HEAD}',
                        f'example/project#7@{HEAD}'):
            with self.subTest(subject=subject):
                args = ['example/project#7']
                if subject:
                    args += ['--simplification-review', f'{subject}={verdict}']
                recorded = subject == f'example/project#7@{HEAD}'
                result = self.asks(*args)
                self.assertEqual(result.returncode, 0 if recorded else 1, result.stdout)
                self.assertIn('product lines: 150', result.stdout)
                if recorded:
                    self.assertTrue(result.stdout.startswith('ASK '))
                    self.assertIn(f'simplification review at {HEAD}: {verdict}', result.stdout)
                else:
                    self.assertTrue(result.stdout.startswith("DON'T ASK "))
                    self.assertIn('simplification review not recorded for this head', result.stdout)
                    self.assertNotIn(verdict, result.stdout)
                [row] = json.loads(self.asks(*args, '--json').stdout)['rows']
                self.assertTrue(row['simplification_review_required'])
                self.assertEqual(row['simplification_review'], verdict if recorded else None)

    def test_failed_or_incomplete_file_read_is_unknown_even_with_verdict(self):
        file = {'path': 'src/feature.py', 'additions': 5}
        cases = {
            'failed read': {'out': '', 'exit': 1},
            'malformed entry': [file_page([{'path': 'src/feature.py'}])],
            'more pages': [file_page([file], more=True)],
            'missing files': [file_page([file], changed=2)],
            'duplicate paths': [file_page([file, file])],
            'moved head': [file_page([file], head=OLD)],
        }
        for label, response in cases.items():
            with self.subTest(label=label):
                self.respond_pr(file_pages=response)
                args = ['example/project#7', '--simplification-review', f'example/project#7@{HEAD}=Keep as is']
                result = self.asks(*args)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn('product lines: unknown', result.stdout)
                [row] = json.loads(self.asks(*args, '--json').stdout)['rows']
                self.assertIsNone(row['size'])
                self.assertIsNone(row['simplification_review_required'])

    def test_pasted_urls_and_bare_default_repo(self):
        self.respond_pr()
        result = self.asks('https://github.com/example/project/pull/7/files?diff=split#discussion_r9',
                           'https://github.com/example/project/pull/8/commits',
                           'https://github.com/example/project/pull/9#pullrequestreview-1',
                           'https://github.com/example/project/pull/10?diff=split',
                           'example/project/pull/11', '#12', '--repo', 'example/project')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual([line.split(':')[0] for line in result.stdout.splitlines() if line.startswith('ASK ')],
                         [f'ASK example/project#{n}' for n in range(7, 13)])

    def test_invalid_pr_urls_do_not_query_github(self):
        urls = [f'{host}/example/project/pull/7' for host in (
            'https://github.com.evil.test', 'https://github.com@evil.test', 'https://other.test')]
        urls += [f'https://github.com/example/project/{path}' for path in (
            'issues/7', 'pull/7abc', 'pull/7/unknown', 'pull/7/files/extra', 'pull/0', 'pull/７')]
        result = self.asks(*urls, '--repo', 'example/project')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(result.stdout.count('not a PR reference'), len(urls), result.stdout)
        self.assertEqual(self.calls(), [])

    def test_not_askable_states(self):
        cases = [({'state': 'MERGED', 'mergedAt': '2026-11-28T09:00:00Z'}, 'merged 2026-11-28T09:00:00Z'),
                 ({'state': 'CLOSED'}, 'closed'),
                 ({'isInMergeQueue': True}, 'already in the merge queue'),
                 ({'isDraft': True}, 'draft'),
                 ({'mergeable': 'CONFLICTING'}, 'conflicting'),
                 ({'mergeable': 'UNKNOWN'}, 'unknown: mergeable is UNKNOWN')]
        for fields, reason in cases:
            with self.subTest(reason=reason):
                self.respond_pr(**fields)
                result = self.asks('https://github.com/example/project/pull/7')
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"DON'T ASK example/project#7: {reason}", result.stdout)

    def test_reviews_since_the_last_push_include_other_commits(self):
        """A review submitted after the push on an older commit still counts, with its full body."""
        pages = [[review('a', 'APPROVED', '2026-11-26T10:00:00Z', OLD, 'old approval')],
                 [review('b', 'APPROVED', '2026-11-27T11:00:00Z', OLD, 'approve\nnit: rename x'),
                  review('c', 'COMMENTED', '2026-11-27T10:30:00Z', HEAD, '<!-- hidden -->looks fine')]]
        self.respond_pr(reviews_pages=pages)
        result = self.asks('example/project#7', '--json')
        [row] = json.loads(result.stdout)['rows']
        self.assertEqual([r['author'] for r in row['reviews']], ['b', 'c'])
        self.assertEqual(row['older_reviews'], 1)
        self.assertEqual(row['reviews'][0]['body'], 'approve\nnit: rename x')
        text = self.asks('example/project#7').stdout
        self.assertIn('    > nit: rename x', text)
        self.assertIn('    > looks fine', text)
        self.assertNotIn('hidden', text)

    def test_latest_decisive_review_per_reviewer_on_the_head(self):
        request = review('alice', 'CHANGES_REQUESTED', '2026-11-27T11:00:00Z', HEAD, 'fix it')
        approval = review('alice', 'APPROVED', '2026-11-27T12:00:00Z', HEAD, 'fixed')
        comment = review('alice', 'COMMENTED', '2026-11-27T13:00:00Z', HEAD)
        cases = [
            ('approval supersedes request across pages', [[request], [approval]], 'ASK'),
            ('request supersedes approval', [[{**approval, 'submitted_at': '2026-11-27T10:30:00Z'}, request]],
             "DON'T ASK"),
            ('another reviewer still blocks', [[request, {**request, 'user': {'login': 'bob'}}, approval]],
             "DON'T ASK"),
            ('dismissed request does not block', [[{**request, 'state': 'DISMISSED'}]], 'ASK'),
            ('comment does not clear request', [[request, comment]], "DON'T ASK"),
            ('approval on another commit does not clear request', [[request, {**approval, 'commit_id': OLD}]],
             "DON'T ASK"),
        ]
        for label, pages, verdict in cases:
            with self.subTest(label=label):
                self.respond_pr(reviews_pages=pages, reviewDecision=None)
                result = self.asks('example/project#7', '--json')
                [row] = json.loads(result.stdout)['rows']
                self.assertEqual(row['verdict'], verdict)
                self.assertEqual(result.returncode, int(verdict != 'ASK'))
                self.assertEqual([r['state'] for r in row['reviews']], [r['state'] for p in pages for r in p])

    def test_github_review_decision_takes_precedence(self):
        request = review('alice', 'CHANGES_REQUESTED', '2026-11-27T11:00:00Z', HEAD)
        cases = [('APPROVED', [[request]], 'ASK'), ('REVIEW_REQUIRED', [[request]], 'ASK'),
                 ('CHANGES_REQUESTED', [[]], "DON'T ASK")]
        for decision, pages, verdict in cases:
            with self.subTest(decision=decision):
                self.respond_pr(reviews_pages=pages, reviewDecision=decision)
                result = self.asks('example/project#7', '--json')
                [row] = json.loads(result.stdout)['rows']
                self.assertEqual(row['verdict'], verdict)
                self.assertEqual(result.returncode, int(verdict != 'ASK'))

    def test_unresolved_review_threads_since_the_last_push_are_reported(self):
        """Missing thread evidence would hide an unresolved review from a merge decision."""
        threads = {'nodes': [{'isResolved': False, 'comments': {
            'nodes': [{'author': {'login': 'alice'}, 'body': 'fix the edge case on Windows',
                       'createdAt': '2026-11-27T11:30:00Z'}],
            'pageInfo': {'hasPreviousPage': False}}}],
            'pageInfo': {'hasNextPage': False}}
        self.respond_pr(reviewThreads=threads)
        result = self.asks('example/project#7', '--json')
        [row] = json.loads(result.stdout)['rows']
        self.assertEqual(row['unresolved_threads'], [{
            'author': 'alice', 'created_at': '2026-11-27T11:30:00Z',
            'excerpt': 'fix the edge case on Windows'}])
        text = self.asks('example/project#7').stdout
        self.assertIn('unresolved review threads since the last push: 1', text)
        self.assertIn('  - alice 2026-11-27T11:30:00Z: fix the edge case on Windows', text)

    def test_terminal_pr_still_reports_unresolved_thread_evidence(self):
        """A terminal verdict must not erase review evidence that is still relevant to the report."""
        threads = {'nodes': [{'isResolved': False, 'comments': {
            'nodes': [{'author': {'login': 'alice'}, 'body': 'still unresolved',
                       'createdAt': '2026-11-27T11:30:00Z'}],
            'pageInfo': {'hasPreviousPage': False}}}],
            'pageInfo': {'hasNextPage': False}}
        self.respond_pr(reviewThreads=threads, state='MERGED', mergedAt='2026-11-28T09:00:00Z')
        [row] = json.loads(self.asks('example/project#7', '--json').stdout)['rows']
        self.assertEqual(row['verdict'], "DON'T ASK")
        self.assertEqual(row['unresolved_threads'], [{
            'author': 'alice', 'created_at': '2026-11-27T11:30:00Z',
            'excerpt': 'still unresolved'}])

    def test_terminal_verdict_survives_incomplete_thread_coverage(self):
        """Incomplete optional evidence must not erase a known terminal PR state."""
        self.respond_pr(reviewThreads={'nodes': [], 'pageInfo': {'hasNextPage': True}},
                        state='MERGED', mergedAt='2026-11-28T09:00:00Z')
        result = self.asks('example/project#7', '--json')
        [row] = json.loads(result.stdout)['rows']
        self.assertEqual(row['verdict'], "DON'T ASK")
        self.assertEqual(row['reason'], 'merged 2026-11-28T09:00:00Z')
        self.assertEqual(row['thread_coverage'], 'unknown: review threads truncated; coverage unknown')

    def test_force_push_moves_the_boundary(self):
        pages = [[review('b', 'CHANGES_REQUESTED', '2026-11-27T11:00:00Z', OLD, 'fix it')]]
        # The old-head request still counts inside the boundary, even with a current-head approval.
        pages[0].append(review('b', 'APPROVED', '2026-11-27T11:30:00Z', HEAD))
        self.respond_pr(reviews_pages=pages)
        self.assertIn('changes requested since the last push', self.asks('example/project#7').stdout)
        self.respond_pr(reviews_pages=pages, timelineItems={'nodes': [{'createdAt': '2026-11-27T12:00:00Z'}]})
        result = self.asks('example/project#7')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('reviews since the last push (2026-11-27T12:00:00+00:00): 1; older: 1', result.stdout)

    def test_bare_reference_needs_one_repository(self):
        result = self.asks('#7')
        self.assertEqual(result.returncode, 1)
        self.assertIn("DON'T ASK #7: unknown: ambiguous #7", result.stdout)
        self.assertEqual(self.calls(), [])
        self.respond_pr()
        self.assertEqual(self.asks('#7', '--repo', 'example/project').returncode, 0)

    def test_read_failure_is_unknown(self):
        self.respond({'gh api graphql': {'out': '', 'exit': 1}})
        result = self.asks('example/project#7')
        self.assertEqual(result.returncode, 1)
        self.assertIn("DON'T ASK example/project#7: unknown: gh exited 1", result.stdout)

    def test_usage_error(self):
        self.assertEqual(self.asks().returncode, 2)
        self.assertEqual(self.asks('#1', '--repo', 'not a repo').returncode, 2)
        for value in (f'example/project#7@{HEAD[:12]}=Keep', f'example/project#7@{HEAD}=   ',
                      f'example/project#7@{HEAD}=Keep\nASK another PR'):
            self.assertEqual(self.asks('example/project#7', '--simplification-review', value).returncode, 2)
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
