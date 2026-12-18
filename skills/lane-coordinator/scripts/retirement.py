"""Bounded advisory inventory. Coverage of indirect/live references belongs to the coordinator."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import stat
import time
from collections import Counter
from contextlib import contextmanager

import open_items

MAX_ENTRIES = 10_000
MAX_DOCUMENT = 1024 * 1024
PR_URL = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)', re.I)
ROW_KEYS = re.compile(r'#\d+|\bO\d+\b|\breports/[^\s`|)\]<>]+', re.I)
REPORT_BYTES = 50_000_000
OLD_GROUP_LIMIT = 20
IDLE_DAYS = 90
DAY_NS = 86_400 * 10**9
EPOCH = dt.date(1970, 1, 1)
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY


@contextmanager
def directory(path, parent=None):
    fd = os.open(path, DIR, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def root_directory(path):
    # Open every component without following links, including ancestors of --root.
    path = path.absolute()
    if '..' in path.parts:
        raise ValueError('--root must not contain ..')
    fd = os.open(path.anchor, DIR)
    try:
        for part in path.parts[1:]:
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def document(root, name, optional=False):
    try:
        fd = os.open(name, FILE, dir_fd=root)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f'{name}: not a regular file')
        data = stream.read(MAX_DOCUMENT + 1)
        if len(data) > MAX_DOCUMENT or stamp(before) != stamp(os.fstat(stream.fileno())):
            raise ValueError(f'{name}: document limit or changed during read')
    return data


def reports(root, prefix):
    groups, unknown_entries = {}, []
    count, deadline = 0, time.monotonic() + 10

    def unknown(path, kind, group):
        unknown_entries.append((path, kind, group))

    def scan(fd, path, group=None, depth=0):
        nonlocal count
        before = stamp(os.fstat(fd))
        with os.scandir(fd) as entries:
            for entry in entries:
                count += 1
                if count > MAX_ENTRIES or depth > 32 or time.monotonic() >= deadline:
                    raise ValueError('reports: traversal limit reached')
                name = f'{path}/{entry.name}'
                numbered = not group and re.match(r'([1-9][0-9]*)[-.]', entry.name)
                key = group or (('numbered', prefix + numbered[1]) if numbered else ('file', name))
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    # If a top-level entry can't be classified, it could be a numbered artifact.
                    unknown(name, 'unreadable entry', key)
                    continue
                mode = info.st_mode
                if stat.S_ISDIR(mode):
                    key = group or ('directory', name)
                    if not entry.name.isprintable():
                        unknown(name, 'directory with non-printable name', key)
                        continue
                    try:
                        with directory(entry.name, fd) as child:
                            if stamp(os.fstat(child)) != stamp(info):
                                raise ValueError(f'{name}: directory changed')
                            scan(child, name, key, depth + 1)
                    except OSError:
                        unknown(name, 'unreadable directory', key)
                elif stat.S_ISREG(mode):
                    groups.setdefault(key, []).append((name, stamp(info)))
                    if not entry.name.isprintable():
                        unknown(name, 'file with non-printable name', key)
                    else:
                        # Check access and identity without reading report bodies.
                        try:
                            probe = os.open(entry.name, FILE, dir_fd=fd)
                            try:
                                if stamp(os.fstat(probe)) != stamp(info):
                                    unknown(name, 'file changed during scan', key)
                            finally:
                                os.close(probe)
                        except OSError:
                            unknown(name, 'unreadable file', key)
                else:
                    kind = {'l': 'symlink', 's': 'socket', 'p': 'FIFO', 'b': 'block device', 'c': 'character device'}
                    unknown(name, kind.get(stat.filemode(mode)[0], 'non-regular entry'), key)
        if stamp(os.fstat(fd)) != before:
            raise ValueError(f'{path}: directory changed during scan')

    with directory('reports', root) as fd:
        scan(fd, 'reports')
    return groups, unknown_entries


def ledger_references(raw, prefix):
    def subject_refs(value):
        if isinstance(value, open_items.Task):
            return f'{prefix}{value.number} {value.project}-{value.number}'
        if isinstance(value, open_items.PR):
            return f'{value.repo}#{value.number} #{value.number} https://github.com/{value.repo}/pull/{value.number}'
        if isinstance(value, open_items.Gate):
            return f'{subject_refs(value.task)} {value.card_hash}'
        if isinstance(value, open_items.Evidence):
            return value.criterion
        return open_items.label(value)

    for item in open_items.parse(raw):
        subject = item.subject
        if isinstance(subject, open_items.PullRequest):
            refs = [subject.pr]
            if follow := subject.after_merge:
                refs.extend([follow.task, follow.actor, follow.action])
        elif isinstance(subject, open_items.Owner):
            refs = [subject.key, subject.evidence]
        elif isinstance(subject, open_items.Gate):
            refs = [subject]
        else:
            refs = [subject.waiting, *subject.requires]
        yield f'OPEN-ITEMS.json:{item.id}', ' '.join([
            item.id, item.topic or '', item.actor, item.action, *(subject_refs(ref) for ref in refs)])


def state_rows(state, prefix):
    closed, references, section, fence = [], [], '', None
    for number, line in enumerate(state.splitlines(), 1):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if marker and (fence is None or marker[1].startswith(fence)):
            fence = marker[1] if fence is None else None
        if not fence and re.match(r'^#{1,6} ', line):
            section = line[3:].strip().casefold() if line.startswith('## ') else ''
        match = not fence and re.match(rf'^\|\s*`?({re.escape(prefix)}[1-9][0-9]*)`?\s*\|', line, re.I)
        cells = line.split('|')
        source = f'STATE.md:{number}'
        pr_numbers = ' '.join(f'#{n}' for n in PR_URL.findall(line))
        if match and (section == 'closed lanes' or (
                section == 'open lanes' and len(cells) == 7 and cells[3].strip().casefold() == 'closed')):
            closed.append((match[1], source, ROW_KEYS.findall(f'{line} {pr_numbers}')))
        else:
            # Includes pending tries, plans, decisions, active lanes and retired markers.
            references.append((source, f'{line} {pr_numbers}'))
    return closed, references


def terms(value):
    name = pathlib.PurePosixPath(value).name
    return (value, name) if '/' in value and name else (value,)


def blockers(keys, references):
    alternatives = [re.escape(key) if key.startswith('#') else r'(?<!\w)' + re.escape(key)
                    for key in sorted(set(keys))]
    pattern = re.compile('(?:' + '|'.join(alternatives) + r')(?!\w)', re.I)
    return [source for source, text in references if pattern.search(text)]


def audit(args, today, lane_prefix):
    root_path = args.root.expanduser()
    try:
        with root_directory(root_path) as root:
            before = stamp(os.fstat(root))
            def snapshot(fd):
                return [document(fd, name, optional) for name, optional in (
                    ('STATE.md', False), ('COORDINATION.md', False),
                    ('OPEN-ITEMS.json', True), ('coordination.json', True))]

            inputs = snapshot(root)
            state, config = (raw.decode('utf-8') for raw in inputs[:2])
            if not state.strip() or not config.strip():
                raise ValueError('empty STATE.md or COORDINATION.md')
            try:
                settings = {} if inputs[3] is None else json.loads(inputs[3], object_pairs_hook=open_items.unique_keys)
                if not isinstance(settings, dict) or not isinstance(settings.get('lane_prefix', ''), (str, type(None))):
                    raise ValueError('expected an object with a string lane prefix when set')
            except ValueError as exc:
                raise ValueError(f'coordination.json: {exc}') from exc
            prefix = args.lane_prefix if args.lane_prefix is not None else lane_prefix(settings, config) or 'W'
            open_items.text(prefix, 'lane prefix', r'[A-Za-z][A-Za-z-]*')
            closed, refs = state_rows(state, prefix)
            if any(count > 1 for count in Counter(key.casefold() for key, _, _ in closed).values()):
                raise ValueError('STATE.md: duplicate closed lane rows')
            if inputs[2] is not None:
                refs.extend(ledger_references(inputs[2], prefix))
            elif re.search(r'\bOpen items:[ \t]*ledger\b', config, re.I):
                raise ValueError('required OPEN-ITEMS.json is missing')
            topics = [(open_items.text(key, 'topic', open_items.SLUG), dt.date.fromisoformat(date),
                       open_items.text(source, 'topic source')) for key, date, source in args.topic]
            if len({key.casefold() for key, _, _ in topics}) != len(topics):
                raise ValueError('duplicate topic')
            refs.extend((open_items.text(source, 'pin source'), open_items.text(key, 'pin key'))
                        for key, source in args.pin)
            groups, unknown_entries = reports(root, prefix)
            with root_directory(root_path) as current:
                if stamp(os.fstat(current)) != before or inputs != snapshot(current):
                    raise ValueError('root or reference inputs changed during scan')
    except (OSError, ValueError, RecursionError) as exc:
        print(f'Unknown: {str(exc)!r}. No nominations or approval list.')
        return 1

    print(f'Retirement audit (advisory, {today} UTC): {str(root_path.absolute())!r}')
    if not args.references_reviewed:
        print('Unknown: live and indirect references not confirmed; no nominations or approval list.')
    unknown_groups = {group for _, _, group in unknown_entries}
    if unknown_entries:
        print('Unknown entries:')
        for path, kind, (_, key) in sorted(unknown_entries):
            print(f'- {path!r}: {kind}; group {key!r} unknown')
    checklist = []

    def consider(label, keys, detail, actions=None, incomplete=False):
        if incomplete:
            print(f'- {label!r}: {detail}; unknown (see Unknown entries)')
            return
        hits = blockers(keys, refs)
        if hits:
            status = 'held by ' + ', '.join(map(repr, dict.fromkeys(hits)))
        elif not args.references_reviewed:
            status = 'unknown'
        else:
            status = 'candidate' if actions is not None else 'advisory only'
        print(f'- {label!r}: {detail}; {status}')
        if actions is not None and not hits and args.references_reviewed:
            checklist.extend(actions())

    def group_keys(key, files):
        return (*terms(key), *lane_keys.get(terms(key)[-1].casefold(), ()),
                *(term for path, _ in files for term in terms(path)))

    lane_keys = {key.casefold(): keys for key, _, keys in closed}
    ranked = sorted((-sum(meta[3] for _, meta in files), group) for group, files in groups.items())
    old_small = []
    print('Report groups >50 MB (largest first, logical bytes):')
    for negative_size, group in ranked:
        total = -negative_size
        files = groups[group]
        _, key = group
        detail = f'{total} bytes across {len(files)} files under reports/'
        if total > REPORT_BYTES:
            consider(key, group_keys(key, files), detail, lambda: [
                f'  - {path!r}: {meta[3]} bytes, stat-sha256={hashlib.sha256(json.dumps(meta).encode()).hexdigest()}; '
                'propose archive; record closure evidence to keep' for path, meta in sorted(files)],
                incomplete=group in unknown_groups)
        elif group not in unknown_groups:
            newest_day = max(meta[4] for _, meta in files) // DAY_NS
            age = (today - EPOCH).days - newest_day
            if age >= IDLE_DAYS:
                old_small.append((key, files, f'{detail}; newest file {age} days old'))
    print(f'Old small groups (advisory, largest first, showing {min(len(old_small), OLD_GROUP_LIMIT)} of {len(old_small)}):')
    for key, files, detail in old_small[:OLD_GROUP_LIMIT]:
        consider(key, group_keys(key, files), detail)
    print('Topics and closed STATE rows:')
    for key, last, source in topics:
        if (age := (today - last).days) >= IDLE_DAYS:
            keys = (key, *terms(source), *terms(re.sub(r':\d+(?::\d+)?$', '', source) or source))
            consider(key, keys, f'{age} days since substantive work; source {source!r}',
                     lambda: [f'  - Mark {key!r} retired; keep archive pointer to {source!r} and reactivation condition'])
    for key, source, keys in closed:
        group = ('numbered', prefix + key[len(prefix):])
        files = groups.get(group, [])
        consider(key, (key, *keys, *(term for path, _ in files for term in terms(path))), f'closed row at {source}',
                 lambda: [f'  - Archive {source} ({key!r}) to STATE-archive.md before trimming STATE'],
                 incomplete=group in unknown_groups)
    if args.references_reviewed:
        print('Exact-list approval checklist (not approval):')
        print('\n'.join(checklist) if checklist else '  No candidates.')
        print('  Recheck live references and exact paths. For artifacts, add retained evidence and content hashes;')
        print('  archive first and verify the copy. Any deletion needs separate owner approval of the exact list.')
        print('  Changed evidence or files require a new list. This command never changes coordinator data.')
    return 0 if args.references_reviewed else 1
