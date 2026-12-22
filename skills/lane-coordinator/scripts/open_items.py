"""Read-only view of OPEN-ITEMS.json; see ../references/open-items.md for the schema.

Both versions are normalized in memory. The view includes parked rows and never
records answers or removes a resolved candidate.
"""
import datetime as dt
import json
import os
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
MERGED = 'PR merged'
UTC_STAMP = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z'


class PR(NamedTuple):
    repo: str
    number: int


class Task(NamedTuple):
    project: str
    number: int
    host: str | None


class FollowUp(NamedTuple):
    task: Task
    actor: str
    action: str


class PullRequest(NamedTuple):
    pr: PR
    head: str
    after_merge: FollowUp | None = None


class Gate(NamedTuple):
    task: Task
    card_hash: str


class Owner(NamedTuple):
    key: str
    wait: str
    evidence: str


class OwnerKey(NamedTuple):
    key: str


class Evidence(NamedTuple):
    criterion: str


Prerequisite = PR | Task | str | Gate | Evidence


class Dependency(NamedTuple):
    waiting: Task | PR | str | Gate | OwnerKey
    requires: tuple[Prerequisite, ...]


class Item(NamedTuple):
    id: str
    subject: PullRequest | Gate | Owner | Dependency
    actor: str
    action: str
    topic: str | None
    not_before: str | None


class Check(NamedTuple):
    status: Literal['open', 'resolved candidate', 'attention', 'unknown']
    detail: str
    unqueued: bool = False


def label(ref: Task | PR | Gate | OwnerKey | str) -> str:
    if isinstance(ref, Task):
        return f'{ref.project}-{ref.number}' + (f' on {ref.host}' if ref.host else '')
    if isinstance(ref, PR):
        return f'{ref.repo}#{ref.number}'
    if isinstance(ref, Gate):
        return f'{label(ref.task)} card {ref.card_hash}'
    if isinstance(ref, OwnerKey):
        return f'owner wait {ref.key}'
    return ref


def pr_readiness(pr: dict) -> Check:
    """Describe a matching open, unqueued head; this is not an ask verdict."""
    details, missing = [], []
    attention = False
    try:
        [node] = pr['commits']['nodes']
        commit = node['commit']
        ci = commit['statusCheckRollup']['state'] if commit['oid'] == pr['headRefOid'] else None
    except (KeyError, TypeError, ValueError):
        ci = None
    if ci in ('ERROR', 'FAILURE'):
        details.append('CI failing')
        attention = True
    elif ci in ('EXPECTED', 'PENDING'):
        details.append('CI running')
    elif ci != 'SUCCESS':
        missing.append('CI unavailable for this head')

    try:
        threads = pr['reviewThreads']
        nodes = threads['nodes']
        if not isinstance(nodes, list) or any(type(node['isResolved']) is not bool for node in nodes):
            raise ValueError
        complete = threads['pageInfo']['hasNextPage'] is False
        count = sum(not node['isResolved'] for node in nodes)
        if count:
            details.append(f'review threads open: {"" if complete else "at least "}{count}')
            attention = True
        if not complete:
            missing.append('review thread coverage incomplete')
    except (KeyError, TypeError, ValueError):
        missing.append('review threads unavailable')

    for value, clear, blocked, blocker, unavailable in (
        (pr.get('isDraft'), (False,), (True,), 'draft', 'draft state unavailable'),
        (pr.get('mergeable'), ('MERGEABLE',), ('CONFLICTING',), 'merge conflict', 'mergeability unavailable'),
        (pr.get('mergeStateStatus'), ('CLEAN', 'HAS_HOOKS'), ('BEHIND', 'BLOCKED', 'DIRTY', 'DRAFT', 'UNSTABLE'),
         f'merge state {pr.get("mergeStateStatus")}', 'merge state unavailable'),
        (pr.get('reviewDecision', ''), (None, 'APPROVED'), ('CHANGES_REQUESTED', 'REVIEW_REQUIRED'),
         f'review decision {pr.get("reviewDecision")}', 'review decision unavailable'),
    ):
        if any(type(value) is type(entry) and value == entry for entry in blocked):
            details.append(blocker)
            attention = True
        elif not any(type(value) is type(entry) and value == entry for entry in clear):
            missing.append(unavailable)
    if missing:
        return Check('unknown', '; '.join(details + missing), unqueued=True)
    return Check('attention' if attention else 'open',
                 '; '.join(details) if details else 'ready for the owner (run the full PR ask check)',
                 unqueued=True)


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


def gate(value: dict) -> Gate:
    return Gate(task(value['task']), text(value['card_hash'], 'card_hash', SHA256))


def waiting_subject(value: object):
    kind = value.get('kind') if isinstance(value, dict) else None
    if kind == 'step':
        return text(fields(value, 'kind id')['id'], 'step id', SLUG)
    if kind == 'task':
        return task(fields(value, 'kind task')['task'])
    if kind == 'pr':
        return pr(fields(value, 'kind repo number'))
    if kind == 'gate':
        return gate(fields(value, 'kind task card_hash'))
    if kind == 'owner':
        return OwnerKey(text(fields(value, 'kind key')['key'], 'owner key', SLUG))
    raise ValueError('invalid waiting subject kind')


def prerequisite(value: object, version: int) -> Prerequisite:
    kind = value.get('kind') if isinstance(value, dict) else None
    if kind == 'merged_pr':
        return pr(fields(value, 'kind repo number'))
    if kind == 'accepted_task_outcome':
        return task(fields(value, 'kind task')['task'])
    if kind == 'accepted_outcome':
        return text(fields(value, 'kind id')['id'], 'outcome id', SLUG)
    if version == 2 and kind == 'delivered_gate':
        return gate(fields(value, 'kind task card_hash'))
    if version == 2 and kind == 'verified_evidence':
        return Evidence(text(fields(value, 'kind evidence')['evidence'], 'evidence'))
    raise ValueError('invalid prerequisite kind')


def subject(kind: object, value: object, version: int) -> PullRequest | Gate | Owner | Dependency:
    if kind == 'pr':
        ref = fields(value, 'repo number head', 'after_merge' if version == 2 else '')
        follow = None
        if 'after_merge' in ref:
            step = fields(ref['after_merge'], 'task actor action')
            follow = FollowUp(task(step['task']), text(step['actor'], 'actor'), text(step['action'], 'action'))
        return PullRequest(pr(ref), text(ref['head'], 'head', rf'[a-f0-9]{{40}}|{SHA256}'), follow)
    if kind == 'gate':
        return gate(fields(value, 'task card_hash'))
    if kind == 'owner' and version == 2:
        ref = fields(value, 'key wait evidence')
        return Owner(text(ref['key'], 'owner key', SLUG), text(ref['wait'], 'wait', 'decision|try|command|reply'),
                     text(ref['evidence'], 'evidence'))
    if kind == 'dependency':
        ref = fields(value, 'waiting requires')
        if version == 1:
            return Dependency(task(ref['waiting']), (prerequisite(ref['requires'], version),))
        if not isinstance(ref['requires'], list) or not ref['requires']:
            raise ValueError('requires must be a nonempty array')
        requires = tuple(prerequisite(entry, version) for entry in ref['requires'])
        if len(set(requires)) != len(requires):
            raise ValueError('duplicate prerequisite')
        return Dependency(waiting_subject(ref['waiting']), requires)
    raise ValueError('invalid item kind')


def parse(raw: bytes) -> list[Item]:
    doc = fields(json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys), 'version items')
    version = doc['version']
    if type(version) is not int or version not in (1, 2):
        raise ValueError('expected ledger version 1 or 2')
    if not isinstance(doc['items'], list):
        raise ValueError('items must be an array')
    items, ids, targets = [], set(), set()
    for index, row in enumerate(doc['items'], 1):
        try:
            row = fields(row, 'id kind subject actor action', 'topic not_before')
            item_id = text(row['id'], 'id', SLUG)
            ref = subject(row['kind'], row['subject'], version)
            if isinstance(ref, PullRequest):
                target = (PullRequest, ref.pr)
            elif isinstance(ref, Owner):
                target = (Owner, ref.key)
            elif isinstance(ref, Dependency):
                target = (Dependency, ref.waiting, frozenset(ref.requires))
            else:
                target = ref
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
            return Check('open' if ref.after_merge else 'resolved candidate', MERGED)
        if pr['state'] == 'CLOSED':
            return Check('attention', 'PR closed without merging')
        if pr['isInMergeQueue']:
            return Check('open', QUEUED)
        return pr_readiness(pr)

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
        checks = [self.check_prerequisite(target) for target in ref.requires]
        if all(result.status == 'resolved candidate' for result in checks):
            status = 'resolved candidate'
        elif any(result.status == 'unknown' for result in checks):
            status = 'unknown'
        elif any(result.status == 'attention' for result in checks):
            status = 'attention'
        else:
            status = 'open'
        details = '; '.join(f'{result.status}: {result.detail}' for result in checks)
        return Check(status, f'{label(ref.waiting)} requires all — {details}')

    def check_prerequisite(self, target: Prerequisite) -> Check:
        result = self.prerequisite_state(target)
        name = target.criterion if isinstance(target, Evidence) else label(target)
        return Check(result.status, f'{name}: {result.detail}')

    def prerequisite_state(self, target: Prerequisite) -> Check:
        if isinstance(target, Evidence):
            return Check('open', 'verify evidence manually')
        if isinstance(target, Gate):
            return self.check_gate(target)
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
        if isinstance(ref, Owner):
            return Check('open', f'owner {ref.wait} ({ref.key}); verify evidence manually: {ref.evidence}')
        return self.check_dependency(ref)


class Scan(NamedTuple):
    rows: list[tuple[Item, Check]]
    empty_since: str | None
    items: dict[str, Item]


def stamp(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def scan(root: pathlib.Path, *, queue_only=False, budget=None) -> Scan:
    path = root / 'OPEN-ITEMS.json'
    with path.open('rb') as stream:
        info = os.fstat(stream.fileno())
        raw = stream.read()
    readers = Readers(root, budget)
    items = parse(raw)
    if budget is not None:
        # A full wake at the tick should not spend the PR budget on lane reads.
        items.sort(key=lambda item: not isinstance(item.subject, PullRequest))
    results = sorted((item, readers.check(item)) for item in items
                     if not queue_only or isinstance(item.subject, PullRequest))
    if stamp(path.stat()) != stamp(info):
        raise ValueError('ledger changed during the check; rerun the view')
    written = utc_stamp(dt.datetime.fromtimestamp(info.st_mtime, dt.timezone.utc)) if not items else None
    return Scan(results, written, {item.id: item for item in items})


def utc_stamp(value: dt.datetime) -> str:
    return value.isoformat(timespec='seconds').replace('+00:00', 'Z')


def observed() -> str:
    return utc_stamp(dt.datetime.now(dt.timezone.utc))


def empty_message(written: str) -> str:
    return f'Open items: 0 — ledger is empty (last written {written})'


def line(item: Item, result: Check) -> str:
    suffix = f' [topic: {item.topic}]' if item.topic else ''
    if item.not_before:
        suffix += f' [not before: {item.not_before}]'
    actor, action, detail = item.actor, item.action, result.detail
    next_label = 'next'
    if isinstance(item.subject, Dependency) and result.status != 'resolved candidate':
        next_label = 'after prerequisites'
    if isinstance(item.subject, PullRequest):
        detail = f'{label(item.subject.pr)}: {detail}'
        next_label = 'recorded action'
        follow = item.subject.after_merge
        if follow and result.detail == MERGED:
            actor, action = follow.actor, f'{follow.action} ({label(follow.task)})'
            next_label = 'after merge, due'
        elif follow:
            suffix += f' [after merge: {follow.actor}: {follow.action} ({label(follow.task)})]'
    return f'{item.id}: {result.status} — {detail}; {next_label}: {actor}: {action}{suffix}'


def view(root: pathlib.Path) -> int:
    try:
        results, empty_since, _ = scan(root)
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(f'OPEN-ITEMS.json: {exc}', file=sys.stderr)
        return 1
    heading = empty_message(empty_since) if empty_since else f'Open items: {len(results)}'
    print(f'{heading} (observed {observed()})')
    for item, result in results:
        print(line(item, result))
    return int(any(result.status == 'unknown' for _, result in results))


class Watch:
    """Diff observations for this process only, with a full view on startup."""

    def __init__(self, root: pathlib.Path, stdout):
        self.root, self.stdout = root, stdout
        self.previous: dict[str, tuple[Item, Check]] = {}
        self.items: dict[str, Item] = {}
        self.last_known: dict[str, tuple[Item, Check, str]] = {}
        self.in_queue: dict[str, PullRequest] = {}
        self.started = False
        self.error = None
        self.empty_since = None

    def poll(self, *, queue_only=False, budget=30) -> bool | None:
        """Report later changes to saved rows or confirmed observations; None on scan failure."""
        try:
            results, empty_since, items = scan(self.root, queue_only=queue_only, budget=budget)
        except (OSError, ValueError, OverflowError, RecursionError) as exc:
            error = str(exc)
            if error != self.error:
                print(f'OPEN-ITEMS.json: unknown — {error} (observed {observed()})',
                      file=self.stdout, flush=True)
            self.error = error
            return None
        changed = self.started and items != self.items
        self.items = items
        now = observed()
        messages = []
        if empty_since and (empty_since != self.empty_since or self.error is not None):
            messages.append(empty_message(empty_since))
        elif not empty_since and self.empty_since and queue_only:
            messages.append(f'Ledger is no longer empty ({len(results)} PR row(s) checked); run the full view for other waits')
        elif not empty_since and (self.empty_since or not self.started or self.error is not None):
            messages.append(f'Open items: {len(results)}' + (' PR row(s)' if queue_only else ''))
        self.started, self.error, self.empty_since = True, None, empty_since
        current = {item.id: (item, result) for item, result in results}
        for item, result in results:
            prior = self.last_known.get(item.id)
            if result.status != 'unknown':
                if prior and prior[0] == item and prior[1] != result:
                    changed = True
                self.last_known[item.id] = (item, result, now)
            previous = self.previous.get(item.id)
            if previous == (item, result):
                continue
            same_target = prior and prior[0].subject == item.subject
            detail = result.detail
            if result.status == 'unknown':
                last = f'last successful check {prior[2]}' if same_target else 'no successful check this run'
                detail += f'; {last}'
            queued = self.in_queue.get(item.id)
            if queued and queued == item.subject and result.unqueued:
                detail = f'PR left the merge queue; {detail}'
            if isinstance(item.subject, PullRequest) and result.detail == QUEUED:
                self.in_queue[item.id] = item.subject
            elif result.unqueued or result.status != 'unknown' or queued != item.subject:
                self.in_queue.pop(item.id, None)
            messages.append(line(item, result._replace(detail=detail)))
        for item_id, (item, _) in self.previous.items():
            if item_id not in current and (not queue_only or isinstance(item.subject, PullRequest)):
                messages.append(f'{item_id}: no longer in this ledger view')
                self.last_known.pop(item_id, None)
                self.in_queue.pop(item_id, None)
        if queue_only:
            current.update((key, value) for key, value in self.previous.items()
                           if key not in current and not isinstance(value[0].subject, PullRequest))
        self.previous = current
        if messages:
            print(f'Open-items check (observed {now})\n' + '\n'.join(messages), file=self.stdout, flush=True)
        return changed
