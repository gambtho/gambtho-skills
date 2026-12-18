import json
import re
import subprocess
import unittest
from pathlib import Path

PROMPT = Path(__file__).resolve().parents[2] / 'prompts/fix-pr.md'


class FixPrPromptTests(unittest.TestCase):
    def test_failing_check_projection_supplies_the_annotations_id(self):
        text = PROMPT.read_text()
        projection = re.search(r'/check-runs --jq \'([^\n\']+)\'', text)[1]
        result = subprocess.check_output(['jq', '-c', projection], input=json.dumps({'check_runs': [
            {'id': 11, 'name': 'test', 'conclusion': 'success'},
            {'id': 22, 'name': 'test', 'conclusion': 'failure'},
        ]}), text=True)
        row = json.loads(result)
        annotations = re.search(r'gh api (repos/\{OWNER\}/\{REPO\}/check-runs/\{CHECK_RUN_ID\}/annotations)', text)[1]
        endpoint = annotations.format(OWNER='example', REPO='project', CHECK_RUN_ID=row['id'])
        self.assertEqual(endpoint, 'repos/example/project/check-runs/22/annotations')

    def test_truncated_review_data_marks_plan_incomplete(self):
        text = PROMPT.read_text()
        collection = text.split('### 2d:', 1)[1].split('### 2e:', 1)[0]
        self.assertEqual(collection.count('pageInfo { hasNextPage }'), 2)
        self.assertRegex(collection, r'(?i)mark the plan as incomplete')
        self.assertIn('Only skip plan generation when coverage is complete', text)
