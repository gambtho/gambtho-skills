import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[2] / 'prompts/fix-pr.md'


# A fake gh emits one response unless the command asks it to follow the next page.
FAKE_GH = '''#!{python}
import json, os, subprocess, sys
args = sys.argv[1:]
assert args[0] == 'api'
if args[1] == 'repos/example/project/commits/example-head/check-runs':
    pages = [dict(check_runs=[dict(id=i, name='test', conclusion=c)
                             for i, c in enumerate(['success', 'neutral', 'skipped', None], start=11)]),
             dict(check_runs=[dict(id=i, name='test', conclusion=c)
                             for i, c in enumerate(['failure', 'cancelled', 'startup_failure'], start=22)])]
else:
    assert args[1] == 'repos/example/project/check-runs/22/annotations', args[1]
    pages = [[dict(message='early warning')], [dict(message='late failure')]]
for index, page in enumerate(pages if '--paginate' in args else pages[:1]):
    if index and os.environ.get('FAIL_SECOND_PAGE') == '1':
        sys.exit(1)
    if '--jq' in args:
        subprocess.run(['jq', '-c', args[args.index('--jq')+1]], input=json.dumps(page), text=True, check=True)
    else:
        print(json.dumps(page))
'''


class FixPrPromptTests(unittest.TestCase):
    def test_reads_failing_runs_and_annotations_from_second_pages(self):
        text = PROMPT.read_text()
        with tempfile.TemporaryDirectory() as temp:
            gh = Path(temp) / 'gh'
            gh.write_text(FAKE_GH.replace('{python}', sys.executable))
            gh.chmod(0o755)

            def run(endpoint, *, check_id='unused', fail=False):
                command = re.search(r'^\s*(gh api \S*' + endpoint + r'[^\n]*)$', text, re.M)[1]
                # Expand only the endpoint: the jq program uses literal braces.
                argv = shlex.split(command)
                argv[2] = argv[2].format(OWNER='example', REPO='project', HEAD_SHA='example-head',
                                         CHECK_RUN_ID=check_id)
                env = dict(os.environ, PATH=f'{temp}{os.pathsep}{os.environ["PATH"]}',
                           FAIL_SECOND_PAGE='1' if fail else '0')
                result = subprocess.run(argv, text=True, capture_output=True, env=env, check=False)
                return result.returncode, [json.loads(line) for line in result.stdout.splitlines()]

            code, rows = run('/check-runs')
            self.assertEqual(code, 0)
            self.assertEqual([row['id'] for row in rows], [22, 23, 24])
            code, annotations = run('/annotations', check_id=rows[0]['id'])
            self.assertEqual(code, 0)
            self.assertEqual([row['message'] for row in annotations], ['early warning', 'late failure'])
            self.assertEqual(run('/annotations', check_id=22, fail=True), (1, [{'message': 'early warning'}]))
            self.assertEqual(run('/check-runs', fail=True), (1, []))

        self.assertIn('mark CI coverage\nincomplete', text)
        self.assertRegex(text, r'mark annotation coverage incomplete')

    def test_truncated_review_data_marks_plan_incomplete(self):
        text = PROMPT.read_text()
        collection = text.split('### 2d:', 1)[1].split('### 2e:', 1)[0]
        self.assertEqual(collection.count('pageInfo { hasNextPage }'), 2)
        self.assertRegex(collection, r'(?i)mark the plan as incomplete')
        self.assertIn('Only skip plan generation when coverage is complete', text)
