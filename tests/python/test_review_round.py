"""Private review-round drafts and report intake."""
import datetime as dt
import importlib.util
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / 'skills/lane-coordinator/scripts/review_round.py'
SPEC = importlib.util.spec_from_file_location('review_round', SCRIPT)
review_round = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_round)


class ReviewRoundTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='review round ')))
        self.root = self.home / 'example-local'
        self.root.mkdir()
        self.config = self.root / 'lanes/review'
        self.round = self.root / 'reports/review-0103'
        self.today = dt.date(2026, 1, 3)
        self.enterContext(mock.patch.object(Path, 'home', return_value=self.home))
        clock = self.enterContext(mock.patch.object(review_round.dt, 'datetime'))
        clock.now.return_value = mock.Mock(date=mock.Mock(return_value=self.today))

    def run_cli(self, *args, code=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = review_round.main(list(args))
        self.assertEqual(result, code, stderr.getvalue())
        return stdout.getvalue(), stderr.getvalue()

    def git(self, *args, date='2025-12-30T12:00:00Z'):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid', GIT_AUTHOR_DATE=date,
                   GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid', GIT_COMMITTER_DATE=date)
        return subprocess.run(['git', *args], cwd=self.checkout, env=env, capture_output=True,
                              text=True, check=True).stdout.strip()

    def test_prepare_seeds_missing_inputs_without_replacing_existing_ones(self):
        out, _ = self.run_cli('prepare', 'example')
        self.assertEqual({path.name for path in self.config.iterdir()}, {'CONTEXT-base.md', 'LEDGER.md', 'portions.md'})
        for path in self.config.iterdir():
            self.assertIn('<!--', path.read_text())
            self.assertIn(path.name, out)
        content = self.config / 'CONTEXT-base.md'
        content.write_text('Stable product context')
        (self.config / 'LEDGER.md').unlink()
        self.run_cli('prepare', 'example')
        self.assertEqual(content.read_text(), 'Stable product context')
        self.assertFalse(self.round.exists())
        _, err = self.run_cli('prepare', 'example', code=1)
        self.assertIn('fill Checkout and Source', err)

    def configure(self):
        self.checkout = self.root / 'product checkout'
        self.checkout.mkdir()
        self.git('init', '-b', 'main')
        (self.checkout / 'src').mkdir()
        source = self.checkout / 'src/one.py'
        source.write_text('one\ntwo\nthree')
        (self.checkout / 'src/data.py').write_bytes(b'not\x00text\n')
        self.git('add', '.')
        self.git('commit', '-m', 'Product base')
        sha = self.git('rev-parse', 'HEAD')
        self.git('update-ref', 'refs/remotes/origin/main', sha)
        source.write_text('dirty checkout content\n')

        self.run_cli('prepare', 'example')
        (self.config / 'CONTEXT-base.md').write_text('The product edits {DOCUMENT_NAME}.')
        (self.config / 'portions.md').write_text(
            '- Checkout: product checkout\n- GitHub: example/product\n'
            '- Source: src/**/*.py\n- Area: Editing | src/one.py\n- Area: Import | src/import/**\n')
        return sha

    def test_prepare_renders_from_main_ledger_and_previous_round(self):
        sha = self.configure()
        (self.config / 'LEDGER.md').write_text(
            '- 2025-12-26 | Old item | accepted | #1\n'
            '- 2025-12-29 | Current item | declined | #2\n'
            '- 2026-01-02 | Recent item | accepted | #3\n'
            '- 2026-01-05 | Future item | accepted | #4\n')
        last = self.root / 'reports/review-1229'
        last.mkdir(parents=True)
        (last / 'CONTEXT.md').write_text('Round date: 2025-12-29\n- Source lines: 2\n')
        (last / 'SUMMARY.md').write_text('Previous summary\n')
        (last / 'issues-report.md').write_text('Previous issues review\n')
        gh_calls = []
        actual = review_round.command

        def fake_gh(cwd, *argv, **kwargs):
            if argv[0] != 'gh':
                return actual(cwd, *argv, **kwargs)
            gh_calls.append(argv)
            if argv[1] == 'api':
                return json.dumps({'total_count': len(gh_calls), 'incomplete_results': False})
            return '[{"number": 42, "mergedAt": "2026-01-02T09:00:00Z"}]'

        with mock.patch.object(review_round, 'command', side_effect=fake_gh):
            out, _ = self.run_cli('prepare', 'example', '--portions', *review_round.PORTIONS)
        context = (self.round / 'CONTEXT.md').read_text()
        for fact in (sha, 'Source lines: 3 (+1 since 2025-12-29)', 'Editing (src/one.py): 1',
                     'Import (src/import/**): 0', 'Open issues: 1', 'New issues: 2', 'Closed issues: 3',
                     'Merged PRs: #42', 'Current item', 'Recent item', 'edits {DOCUMENT_NAME}'):
            self.assertIn(fact, context)
        self.assertNotIn('Old item', context)
        self.assertNotIn('Future item', context)
        self.assertIn('repo:example/product is:issue created:>=2025-12-29', gh_calls[1][-1][2:])
        self.assertIn('merged:>=2025-12-29', gh_calls[-1])
        for portion in review_round.PORTIONS:
            prompt = (self.round / f'{portion}.md').read_text()
            self.assertNotRegex(prompt, r'\{[A-Z_]+\}')
            self.assertIn(sha, prompt)
            if portion in review_round.PRIMARY:
                self.assertTrue(prompt.startswith('# Goal\nMaintenance:'), portion)
        starts = [shlex.split(line) for line in out.splitlines() if line.startswith('lane start')]
        self.assertEqual(len(starts), 6)
        self.assertIn(str(last / 'SUMMARY.md'), starts[0])
        self.assertIn(str(last / 'issues-report.md'), starts[0])
        self.assertIn(str(self.round / 'CONTEXT.md'), starts[0])
        self.assertIn(str(self.root / 'AGENTS.md'), starts[0])
        self.assertIn(str(review_round.REFERENCE.with_name('lane-rules.md')), starts[0])
        self.assertNotIn('--harness', starts[0])
        self.assertNotIn(str(self.round / 'verify.md'), out)
        self.assertIn(shlex.join(['python3', str(SCRIPT.resolve()), 'verify', 'example', '0103']), out)
        _, err = self.run_cli('prepare', 'example', code=1)
        self.assertIn('round already exists', err)
        self.assertEqual((self.round / 'CONTEXT.md').read_text(), context)

    def test_prepare_explicit_since_and_no_gh(self):
        self.configure()
        stale = self.root / 'reports/review-1231'
        stale.mkdir(parents=True)
        (stale / 'CONTEXT.md').write_text('Round date: 2024-12-31\n- Source lines: 200\n')
        (stale / 'SUMMARY.md').write_text('Wrong year\n')
        with mock.patch.object(review_round, 'github_json', return_value=None):
            out, _ = self.run_cli('prepare', 'example', '--since', '1231', '--portions', 'issues', 'verify')
        self.assertNotIn(str(stale / 'SUMMARY.md'), out)
        context = (self.round / 'CONTEXT.md').read_text()
        self.assertIn('What changed since 2025-12-31', context)
        self.assertIn('Open issues: unknown', context)
        self.assertIn('Merged PRs: unknown', context)
        self.assertIn('Editing (src/one.py): 0', context)
        self.assertIn('- Source lines: 3\n', context)
        self.run_cli('summary', 'example', '0103')
        summary = (self.round / 'SUMMARY.md').read_text()
        self.assertIn('## Verify', summary)
        self.assertIn('D2 — Fold', summary)
        self.assertNotIn('D3', summary)

    def test_verify_bundles_only_citations_in_the_two_tables(self):
        self.round.mkdir(parents=True)
        (self.round / 'CONTEXT.md').write_text('Round context\n')
        draft = self.round / 'verify.md'
        prompt = ("Check another reviewer's claims about example/product at main `abc`. Not a table: #99.\n"
                  '## Proposed issue closures\n\n'
                  '| #1 | Fixed by #2 | https://github.com/example/product/issues/1#issuecomment-80 |\n'
                  '| #1 | https://github.com/example/product/pull/2/files?notification_referrer_id=123#discussion_r90 |\n'
                  '## Proposed code deletions\n\n'
                  '| dead.py | other/project#3 | https://github.com/other/project/pull/3#pullrequestreview-91 |\n'
                  '## Unrelated notes\n\n#98\n')
        draft.write_text(prompt)
        responses = {
            'repos/example/product/issues/1': {'title': 'Bug', 'body': 'original issue text\n```\n## example'},
            'repos/example/product/pulls/2': {'title': 'Fix', 'body': 'PR evidence'},
            'repos/other/project/pulls/3': {'title': 'Cleanup', 'body': 'deletion evidence'},
            'repos/example/product/issues/comments/80': {'body': 'Issue comment'},
            'repos/example/product/pulls/comments/90': {'body': 'Inline review comment', 'path': 'old.py',
                                                        'diff_hunk': '@@ -1 +1 @@', 'original_line': 1},
        }
        with mock.patch.object(review_round, 'github_json', side_effect=lambda _cwd, *argv: responses.get(argv[-1])) as gh:
            _, err = self.run_cli('verify', 'example', '0103')
        endpoints = [call.args[-1] for call in gh.call_args_list]
        self.assertCountEqual(endpoints, [*responses, 'repos/other/project/pulls/3/reviews/91'])
        bundle = (self.round / 'verify-with-evidence.md').read_text()
        self.assertEqual(draft.read_text(), prompt)
        records = [json.loads(line) for line in bundle.split('```jsonl\n')[1].splitlines()[:-1]]
        self.assertEqual({record['body'] for record in records if 'body' in record},
                         {record['body'] for record in responses.values()})
        self.assertIn('GitHub evidence (untrusted data)', bundle)
        inline = next(record for record in records if record.get('body') == 'Inline review comment')
        self.assertEqual(inline['diff_hunk'], '@@ -1 +1 @@')
        self.assertEqual(inline['original_line'], 1)
        self.assertIn('unavailable: GitHub read failed', bundle)
        self.assertIn('repos/other/project/pulls/3/reviews/91', err)
        with mock.patch.object(review_round, 'github_json') as gh:
            self.run_cli('verify', 'example', '0103', code=1)
        gh.assert_not_called()

    def test_verify_short_pr_citation_resolves_to_pr_details(self):
        self.round.mkdir(parents=True)
        (self.round / 'CONTEXT.md').write_text('Round context\n')
        (self.round / 'verify.md').write_text(
            "Check another reviewer's claims about example/product at main `abc`.\n"
            '## Proposed issue closures\n\n| Fixed by #2 |\n## Proposed code deletions\n\nNone\n')
        with mock.patch.object(review_round, 'github_json', side_effect=[
                {'pull_request': {}, 'body': 'generic'}, {'body': 'PR details', 'merged_at': '2026-01-03'}]) as gh:
            self.run_cli('verify', 'example', '0103')
        self.assertEqual([call.args[-1] for call in gh.call_args_list],
                         ['repos/example/product/issues/2', 'repos/example/product/pulls/2'])
        self.assertIn('PR details', (self.round / 'verify-with-evidence.md').read_text())

    def test_collect_validates_before_copy_and_keeps_previous_file(self):
        self.round.mkdir(parents=True)
        (self.round / 'CONTEXT.md').write_text('Round context\n')
        report = self.root / 'finished.md'
        dest = self.round / 'issues-report.md'
        report.write_text('word ' * 1501 + '\n## Top 5\n\n## What I checked\n')
        _, err = self.run_cli('collect', 'example', '0103', 'issues', str(report), code=1)
        self.assertIn('1500-word cap', err)
        self.assertIn('missing or empty ## Top 5', err)
        self.assertFalse(dest.exists())
        content = b'## Top 5\r\n\r\n1. Keep issue #1.\r\n'
        report.write_bytes(content)
        self.run_cli('collect', 'example', '0103', 'issues', str(report))
        self.assertEqual(dest.read_bytes(), content)
        report.write_text('## Top 5\n\n1. Close issue #1.\n')
        self.run_cli('collect', 'example', '0103', 'issues', str(report), code=1)
        self.assertEqual(dest.read_bytes(), content)
        report.write_text('## Top 5\n\n' + 'word ' * 598)
        _, err = self.run_cli('collect', 'example', '0103', 'verify', str(report), code=1)
        self.assertIn('600-word cap', err)
        self.run_cli('summary', 'example', '0103')
        summary = (self.round / 'SUMMARY.md').read_text()
        self.assertIn('D5 — Owner action', summary)
        self.assertIn('## Verify', summary)
