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
import sys
from typing import Literal, NamedTuple

SLUG = r'[A-Za-z0-9][A-Za-z0-9_.-]*'
REPO = r'[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+'
SHA256 = r'[a-f0-9]{64}'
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


def check_pr(ref: PullRequest) -> Check:
    return Check('unknown', 'PR reader not wired')


def check_gate(ref: Gate) -> Check:
    return Check('unknown', 'gate reader not wired')


def check_dependency(ref: Dependency) -> Check:
    return Check('unknown', 'dependency reader not wired')


def check(item: Item) -> Check:
    """Dispatch by subject type. Unavailable evidence is a row-level unknown."""
    ref = item.subject
    if isinstance(ref, PullRequest):
        return check_pr(ref)
    if isinstance(ref, Gate):
        return check_gate(ref)
    return check_dependency(ref)


def view(root: pathlib.Path) -> int:
    path = root / 'OPEN-ITEMS.json'
    try:
        raw = path.read_bytes()
        results = [(item, check(item)) for item in parse(raw)]
        if path.read_bytes() != raw:
            raise ValueError('ledger changed during the check; rerun the view')
    except (OSError, ValueError, RecursionError) as exc:
        print(f'OPEN-ITEMS.json: {exc}', file=sys.stderr)
        return 1
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    print(f'Open items: {len(results)} (observed {now})')
    for item, result in results:
        suffix = f' [topic: {item.topic}]' if item.topic else ''
        if item.not_before:
            suffix += f' [not before: {item.not_before}]'
        print(f'{item.id}: {result.status} — {result.detail}; next: {item.actor}: {item.action}{suffix}')
    return 1 if any(result.status == 'unknown' for _, result in results) else 0
