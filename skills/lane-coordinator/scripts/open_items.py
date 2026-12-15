"""File contract and read-only view for OPEN-ITEMS.json.

Version 1 is {"version": 1, "items": [...]}. Each item has a stable slug
`id`, `kind`, `subject`, `actor`, `action`, and optional `topic` (slug) and
`not_before` (UTC YYYY-MM-DDTHH:MM:SSZ). The view sorts by ID and includes
parked items. It never records status or removes a resolved candidate.

Subjects:
- pr: {repo, number, head}; head is a full, lowercase commit hash.
- gate: {task: {project, number, host?}, card_hash}; hash is the exact SHA-256.
- dependency: {waiting: {project, number, host?}, requires: {kind, ...}}.
  The predicate is merged_pr (repo, number), accepted_task_outcome (task),
  or accepted_outcome (id). The latter refers to a stable outcome slug.

Numbers are positive integers. A PR's repo/number is stable across head
changes. A replacement card hash is a distinct decision target. Dependency
identity includes both the waiting task and the exact prerequisite.
"""
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
import time

import asks
from typing import Literal, NamedTuple

SLUG = r'[A-Za-z0-9][A-Za-z0-9_.-]*'
REPO = r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+'
SHA256 = r'[a-f0-9]{64}'
QUEUED = 'in the merge queue'
UNQUEUED = 'PR is open and not in the merge queue; verify before asking'
UTC_STAMP = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z'


class PR(NamedTuple):
    repo: str
    number: int


class Task(NamedTuple):
    project: str
    number: int
    host: str | None


class PullRequest(NamedTuple):
    pr: PR
    head: str


class Gate(NamedTuple):
    task: Task
    card_hash: str


class Dependency(NamedTuple):
    waiting: Task
    requires: PR | Task | str


class Item(NamedTuple):
    id: str
    subject: PullRequest | Gate | Dependency
    actor: str
    action: str
    topic: str | None
    not_before: str | None


class Check(NamedTuple):
    status: Literal['open', 'resolved candidate', 'attention', 'unknown']
    detail: str


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('duplicate JSON object key')
    return values


def fields(value: object, required: str, optional: str = '') -> dict:
    keys = set(required.split())
    if not isinstance(value, dict) or not keys <= value.keys() <= keys | set(optional.split()):
        raise ValueError(f'expected fields: {required}' + (f'; optional: {optional}' if optional else ''))
    return value


def text(value: object, name: str, pattern: str | None = None) -> str:
    if (not isinstance(value, str) or not value.strip() or not value.isprintable()
            or (pattern is not None and not re.fullmatch(pattern, value))):
        raise ValueError(f'invalid {name}')
    return value


def number(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError('number must be a positive integer')
    return value


def pr(value: dict) -> PR:
    repo = text(value['repo'], 'repo', REPO).lower()
    if repo.split('/')[1] in ('.', '..'):
        raise ValueError('invalid repo')
    return PR(repo, number(value['number']))


def task(value: object) -> Task:
    ref = fields(value, 'project number', 'host')
    return Task(text(ref['project'], 'project', SLUG), number(ref['number']),
                text(ref['host'], 'host', SLUG) if 'host' in ref else None)


def prerequisite(value: object) -> PR | Task | str:
    kind = value.get('kind') if isinstance(value, dict) else None
    if kind == 'merged_pr':
        return pr(fields(value, 'kind repo number'))
    if kind == 'accepted_task_outcome':
        return task(fields(value, 'kind task')['task'])
    if kind == 'accepted_outcome':
        return text(fields(value, 'kind id')['id'], 'outcome id', SLUG)
    raise ValueError('invalid prerequisite kind')


def subject(kind: object, value: object) -> PullRequest | Gate | Dependency:
    if kind == 'pr':
        ref = fields(value, 'repo number head')
        return PullRequest(pr(ref), text(ref['head'], 'head', rf'[a-f0-9]{{40}}|{SHA256}'))
    if kind == 'gate':
        ref = fields(value, 'task card_hash')
        return Gate(task(ref['task']), text(ref['card_hash'], 'card_hash', SHA256))
    if kind == 'dependency':
        ref = fields(value, 'waiting requires')
        return Dependency(task(ref['waiting']), prerequisite(ref['requires']))
    raise ValueError('invalid item kind')


def parse(raw: bytes) -> list[Item]:
    doc = fields(json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys), 'version items')
    if type(doc['version']) is not int or doc['version'] != 1:
        raise ValueError('expected ledger version 1')
    if not isinstance(doc['items'], list):
        raise ValueError('items must be an array')
    items, ids, targets = [], set(), set()
    for index, row in enumerate(doc['items'], 1):
        try:
            row = fields(row, 'id kind subject actor action', 'topic not_before')
            item_id = text(row['id'], 'id', SLUG)
            ref = subject(row['kind'], row['subject'])
            target = (type(ref), ref.pr if isinstance(ref, PullRequest) else ref)
            if item_id in ids:
                raise ValueError(f'duplicate id: {item_id}')
            if target in targets:
                raise ValueError(f'duplicate subject for {item_id}')
            topic = text(row['topic'], 'topic', SLUG) if 'topic' in row else None
            parked = text(row['not_before'], 'not_before', UTC_STAMP) if 'not_before' in row else None
            if parked:
                dt.datetime.fromisoformat(parked[:-1] + '+00:00')
            items.append(Item(item_id, ref, text(row['actor'], 'actor'), text(row['action'], 'action'), topic, parked))
            ids.add(item_id)
            targets.add(target)
        except ValueError as exc:
            raise ValueError(f'item {index}: {exc}') from exc
    return sorted(items, key=lambda item: item.id)


class Readers:
    """One pass; cache successes and failures, never across observations."""

    def __init__(self, root: pathlib.Path, budget: float | None):
        self.root = root
        self.deadline = None if budget is None else time.monotonic() + budget
        self.cache = {}

    def timeout(self) -> float:
        left = asks.TIMEOUT if self.deadline is None else self.deadline - time.monotonic()
        if left <= 0:
            raise ValueError('check budget exhausted')
        # Leave time for other sources in a watch pass if one is offline.
        return min(asks.TIMEOUT if self.deadline is None else 10, left)

    def read(self, key, fetch):
        if key not in self.cache:
            try:
                self.cache[key] = fetch()
            except (asks.ReadError, OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
                self.cache[key] = None
        return self.cache[key]

    def pull(self, pr: PR):
        return self.read(pr, lambda: asks.live_pr(*pr, timeout=self.timeout()))

    def lane(self, host: str, *args: str):
        def fetch():
            result = subprocess.run(['lane', '--host', host, *args, '--json'], capture_output=True,
                                    text=True, stdin=subprocess.DEVNULL, timeout=self.timeout(), check=False)
            data = json.loads(result.stdout) if result.returncode == 0 else None
            return data if isinstance(data, dict) else None
        return self.read((host, *args), fetch)

    def task_row(self, task: Task) -> dict | None:
        data = self.lane(task.host or 'local', 'status', task.project)
        if not data or data.get('stale') is not False or data.get('partial') or data.get('truncated'):
            return None
        rows, retired = data.get('rows'), data.get('retired', [])
        if not isinstance(rows, list) or not isinstance(retired, list):
            return None
        matches = [row for row in rows + retired if isinstance(row, dict)
                   and row.get('lane') == f'{task.project}-{task.number}']
        if len(matches) == 1 and matches[0].get('fresh') is not False:
            return matches[0]
        return None

    def check_pr(self, ref: PullRequest) -> Check:
        pr = self.pull(ref.pr)
        if pr is None:
            return Check('unknown', 'PR state, head or queue unavailable')
        if pr['headRefOid'] != ref.head:
            return Check('attention', f"PR head changed to {pr['headRefOid']}; reverify")
        if pr['state'] == 'MERGED':
            return Check('resolved candidate', 'PR merged')
        if pr['state'] == 'CLOSED':
            return Check('attention', 'PR closed without merging')
        if pr['isInMergeQueue']:
            return Check('open', QUEUED)
        return Check('attention', UNQUEUED)

    def check_gate(self, ref: Gate) -> Check:
        row = self.task_row(ref.task)
        if row is None or row.get('card_error'):
            return Check('unknown', 'lane status or card unavailable')
        card = row.get('card')
        current = card.get('sha256') if isinstance(card, dict) else None
        if isinstance(current, str) and re.fullmatch(SHA256, current) and current != ref.card_hash:
            return Check('attention', 'current card hash differs; verify the decision target')
        if current == ref.card_hash and row.get('attention') in ('decision', 'preparing'):
            return Check('open', 'matching question is pending')
        # Pane-answer status includes only a short list of recent decision IDs. Look up
        # exact receipts rather than treating a recorded decision or missing card as delivery.
        if ref.task.host in (None, 'local') and row.get('answer_channel') != 'mailbox':
            notes = row.get('answers')
            for note in notes if isinstance(notes, list) else []:
                identifier = note.get('id') if isinstance(note, dict) else None
                if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', identifier):
                    continue
                lane = f'{ref.task.project}-{ref.task.number}'
                receipt = self.lane('local', 'answer', lane, identifier, '--lookup')
                if (receipt and receipt.get('lane') == lane and receipt.get('stage') == 'Sent'
                        and receipt.get('card_sha256') == ref.card_hash):
                    return Check('resolved candidate', 'matching answer delivery confirmed')
        return Check('unknown', 'matching question or confirmed delivery not visible; inspect its receipt')

    def check_dependency(self, ref: Dependency) -> Check:
        target = ref.requires
        if isinstance(target, PR):
            pr = self.pull(target)
            if pr is None:
                return Check('unknown', 'prerequisite PR unavailable')
            if pr['state'] == 'MERGED':
                return Check('resolved candidate', 'prerequisite PR merged')
            if pr['state'] == 'CLOSED':
                return Check('attention', 'prerequisite PR closed without merging')
            return Check('open', 'prerequisite PR has not merged')
        if isinstance(target, Task):
            row = self.task_row(target)
            if row and row.get('state') in ('retired', 'set-aside'):
                return Check('attention', 'prerequisite task closed; verify its outcome separately')
            return Check('unknown', 'no recorded outcome acceptance keyed by task; use a named outcome')
        state = self.read('STATE.md', lambda: (self.root / 'STATE.md').read_text(encoding='utf-8'))
        outcomes = re.search(r'^## Outcomes\b[^\n]*\n(.*?)(?=^#{1,2} |\Z)', state or '', re.M | re.S)
        rows = [line.strip().strip('|').split('|') for line in outcomes[1].splitlines()
                if line.lstrip().startswith('|')] if outcomes else []
        matches = [[cell.strip().strip('`') for cell in row] for row in rows
                   if row[0].strip().strip('`') == target]
        if len(matches) == 1 and len(matches[0]) == 5:
            _, _, status, evidence, tried = matches[0]
            if status == 'works' and evidence not in ('', '-', '—') and re.match(r'\d{4}-\d{2}-\d{2}\b', tried):
                return Check('resolved candidate', 'named outcome recorded as works')
            if status in ('partly', 'untried', 'awaiting try'):
                return Check('open', 'named outcome not yet accepted')
            if status in ("doesn't", 'cancelled', 'canceled'):
                return Check('attention', 'named outcome did not pass or was cancelled')
        return Check('unknown', 'named outcome acceptance missing or ambiguous in STATE')

    def check(self, item: Item) -> Check:
        ref = item.subject
        if isinstance(ref, PullRequest):
            return self.check_pr(ref)
        if isinstance(ref, Gate):
            return self.check_gate(ref)
        return self.check_dependency(ref)


def scan(root: pathlib.Path, *, queue_only=False, budget=None) -> list[tuple[Item, Check]]:
    path = root / 'OPEN-ITEMS.json'
    raw = path.read_bytes()
    readers = Readers(root, budget)
    items = parse(raw)
    if budget is not None:
        # A full wake at the tick should not spend the PR budget on lane reads.
        items.sort(key=lambda item: not isinstance(item.subject, PullRequest))
    results = sorted((item, readers.check(item)) for item in items
                     if not queue_only or isinstance(item.subject, PullRequest))
    if path.read_bytes() != raw:
        raise ValueError('ledger changed during the check; rerun the view')
    return results


def observed() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def line(item: Item, result: Check) -> str:
    suffix = f' [topic: {item.topic}]' if item.topic else ''
    if item.not_before:
        suffix += f' [not before: {item.not_before}]'
    return f'{item.id}: {result.status} — {result.detail}; next: {item.actor}: {item.action}{suffix}'


def view(root: pathlib.Path) -> int:
    try:
        results = scan(root)
    except (OSError, ValueError, RecursionError) as exc:
        print(f'OPEN-ITEMS.json: {exc}', file=sys.stderr)
        return 1
    print(f'Open items: {len(results)} (observed {observed()})')
    for item, result in results:
        print(line(item, result))
    return int(any(result.status == 'unknown' for _, result in results))


class Watch:
    """Diff observations for this process only, with a full view on startup."""

    def __init__(self, root: pathlib.Path, stdout):
        self.root, self.stdout = root, stdout
        self.previous: dict[str, tuple[Item, Check]] = {}
        self.last_known: dict[str, tuple[Item, Check, str]] = {}
        self.started = False
        self.error = None

    def poll(self, *, queue_only=False, budget=30):
        try:
            results = scan(self.root, queue_only=queue_only, budget=budget)
        except (OSError, ValueError, RecursionError) as exc:
            error = str(exc)
            if error != self.error:
                print(f'OPEN-ITEMS.json: unknown — {error} (observed {observed()})',
                      file=self.stdout, flush=True)
            self.error = error
            return
        now = observed()
        messages = []
        if not self.started or self.error is not None:
            messages.append(f'Open items: {len(results)}' + (' PR row(s)' if queue_only else ''))
            self.started, self.error = True, None
        current = {item.id: (item, result) for item, result in results}
        for item, result in results:
            prior = self.last_known.get(item.id)
            if result.status != 'unknown':
                self.last_known[item.id] = (item, result, now)
            if self.previous.get(item.id) == (item, result):
                continue
            same_target = prior and prior[0].subject == item.subject
            if result.status == 'unknown':
                last = f'last successful check {prior[2]}' if same_target else 'no successful check this run'
                result = Check('unknown', f'{result.detail}; {last}')
            elif same_target and result.detail == UNQUEUED and prior[1].detail == QUEUED:
                result = Check('attention', 'PR left the merge queue; verify before asking')
            messages.append(line(item, result))
        for item_id, (item, _) in self.previous.items():
            if item_id not in current and (not queue_only or isinstance(item.subject, PullRequest)):
                messages.append(f'{item_id}: no longer in this ledger view')
                self.last_known.pop(item_id, None)
        if queue_only:
            current.update((key, value) for key, value in self.previous.items()
                           if key not in current and not isinstance(value[0].subject, PullRequest))
        self.previous = current
        if messages:
            print(f'Open-items check (observed {now})\n' + '\n'.join(messages), file=self.stdout, flush=True)
