"""Bounded advisory inventory. Coverage of indirect/live references belongs to the coordinator."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import threading
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from typing import NamedTuple

import open_items

MAX_ENTRIES = 10_000
MAX_DOCUMENT = 1024 * 1024
PR_URL = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)', re.I)
ROW_KEYS = re.compile(r'#\d+|\bO\d+\b|\breports/[^\s`|)\]<>]+', re.I)
REPORT_BYTES = 50_000_000
OLD_GROUP_LIMIT = 20
OLD_REPORT_DAYS = 90
HISTORY_SECONDS = 60
MAX_HISTORY_PATH_BYTES = 16 * MAX_DOCUMENT
MAX_HISTORY_BYTES = 512 * MAX_DOCUMENT
NEXT_STEP = 'Next: reconcile live and indirect references, then rerun the same retirement-audit command with --references-reviewed.'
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
    return item_references(open_items.parse(raw), prefix)


def item_references(items, prefix):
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

    for item in items:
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


class TopicRow(NamedTuple):
    slug: str
    label: str
    lane: str
    keys: tuple
    date: dt.date | None
    record: tuple


ACTIVITY_DATE = re.compile(r'(?:^|[;|])\s*(?:Last activity|Last updated|Date):\s*(\d{4}-\d{2}-\d{2})\s*(?=$|[;|])', re.I | re.M)
TOPIC_FIELD = re.compile(rf'^(?:Topic|Project):\s*({open_items.SLUG})[ \t]*$', re.I | re.M)


def activity_date(text):
    dates = []
    for value in ACTIVITY_DATE.findall(text):
        try:
            dates.append(dt.date.fromisoformat(value))
        except ValueError:
            continue
    return max(dates, default=None)


def topic_slug(label):
    label = label.strip(' `*').lower()
    if label.isascii():
        return re.sub(r'[^a-z0-9_.-]+', '-', label).strip('._-')
    return ''


def lane_mentions(text, prefix):
    return re.findall(rf'(?<!\w){re.escape(prefix)}[1-9][0-9]*(?!\w)', text, re.I)


def state_topics(text, prefix):
    rows, section, fence, comment = {}, '', None, False
    for number, line in enumerate(text.splitlines(), 1):
        if comment or '<!--' in line:
            comment = '-->' not in line
            continue
        if marker := re.match(r'^ {0,3}(`{3,}|~{3,})', line):
            if fence is None or marker[1].startswith(fence):
                fence = marker[1] if fence is None else None
            continue
        if fence:
            continue
        if re.match(r'^#{1,6} ', line):
            section = re.sub(r'\s+\([^)]*\)\s*$', '', line[3:]).strip().casefold() if line.startswith('## ') else ''
        if not (line.startswith('|') and line.rstrip().endswith('|')):
            continue
        cells = tuple(cell.strip() for cell in line.strip()[1:-1].split('|'))
        lane = ''
        if section == 'plans in flight' and len(cells) == 6 and cells[0].casefold() != 'plan':
            label = re.sub(r'^\[([^]]+)\]\([^)]+\)$', r'\1', cells[0]).strip(' `*')
        elif (section in {'open lanes', 'closed lanes'} and len(cells) == 5
              and re.fullmatch(rf'{re.escape(prefix)}[1-9][0-9]*', cells[0].strip('`'), re.I)):
            lane = cells[0].strip('`').casefold()
            label = cells[1].split(';', 1)[0].strip(' `*')
        else:
            continue
        slug = topic_slug(label)
        if not slug or not re.search(r'[a-z]', slug) or label.startswith('<'):
            continue
        links = ROW_KEYS.findall(line) + lane_mentions(line, prefix) + [f'#{n}' for n in PR_URL.findall(line)]
        if not lane:
            source = re.search(r'\]\(([^)]+)\)', cells[1])
            path = source[1] if source else cells[1].strip('`')
            if re.fullmatch(r'(?:https://[^\s]+|[^\s]+\.md(?:#[^\s]+)?)', path):
                links.append(path.split('#', 1)[0])
        rows[TopicRow(slug, label, lane, tuple(dict.fromkeys(links)), activity_date(line), cells)] = f'STATE.md:{number}'
    return rows


def ledger_topics(items, prefix):
    return {TopicRow(item.topic.casefold(), item.topic, '', tuple(ROW_KEYS.findall(text) + lane_mentions(text, prefix)),
                     None, item): source
            for item, (source, text) in zip(items, item_references(items, prefix)) if item.topic}


def numbered_artifact(path, prefix):
    match = re.fullmatch(rf'(reports|lanes)/(?:{re.escape(prefix)})?([1-9][0-9]*)[-.]([^/]+)', path, re.I)
    if not match:
        return '', ''
    slug = ''
    if match[1] == 'lanes' and (name := re.fullmatch(rf'({open_items.SLUG})\.md', match[3], re.I)):
        if name[1].casefold() not in {'prompt', 'task'}:
            slug = name[1].casefold()
    return (prefix + match[2]).casefold(), slug


def git_history(path, prefix):
    """Read the selected folder's first-parent changes, without updating Git's index."""
    deadline = time.monotonic() + HISTORY_SECONDS
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1', GIT_OPTIONAL_LOCKS='0')
    command = ['git', '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false', '-C', str(path)]

    def time_left():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('Git history time limit reached')
        return remaining

    def git(*args, missing_repo=False):
        result = subprocess.run([*command, *args], env=env, capture_output=True, timeout=time_left())
        if result.returncode:
            if missing_repo and b'not a git repository' in result.stderr:
                return None
            raise ValueError(f'git {args[0]} failed')
        return result.stdout

    @contextmanager
    def git_pipe(*args):
        # Kill the child at the deadline even if a pipe read is blocked.
        with subprocess.Popen([*command, *args], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            timer = threading.Timer(time_left(), child.kill)
            timer.start()
            try:
                yield child
                child.stdin.close()
                status = child.wait(timeout=time_left())
                if status:
                    raise ValueError(f'git {args[0]} failed')
            except (OSError, ValueError):
                time_left()  # A killed child may surface first as a pipe error.
                raise
            finally:
                timer.cancel()
                if child.poll() is None:
                    child.kill()
                timer.join()

    location = git('rev-parse', '--is-shallow-repository', '--show-prefix', missing_repo=True)
    if location is None:
        return {}, {}, None, set(), 'no Git history'
    shallow, _, folder = os.fsdecode(location).partition('\n')
    folder = folder.removesuffix('\n')
    if shallow != 'false':
        raise ValueError('shallow Git history')
    head = git('rev-parse', '--verify', 'HEAD').decode().strip()
    meta_paths = ('STATE.md', 'OPEN-ITEMS.json')
    paths = [f':(top,literal){folder}{name}' for name in meta_paths]
    glob_folder = re.sub(r'([\\*?\[])', r'\\\1', folder)
    for directory_name in ('reports', 'lanes'):
        for start in ('[0-9]', f'{prefix}[0-9]'):
            paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*')
    with git_pipe('log', '--first-parent', '--diff-merges=first-parent', '--no-show-signature',
                  '--no-renames', '--raw', '--no-abbrev', '-z', '--format=%x1e%H%x00%ct', head, '--', *paths) as log:
        raw = log.stdout.read(MAX_HISTORY_PATH_BYTES + 1)
        if len(raw) > MAX_HISTORY_PATH_BYTES:
            raise ValueError('Git path history size limit reached')
    tokens = iter(raw.split(b'\0'))
    history = []
    for token in tokens:
        if token.startswith(b'\x1e'):
            revision = token[1:].decode('ascii')
            day = dt.datetime.fromtimestamp(int(next(tokens)), dt.timezone.utc).date()
            history.append((revision, day, []))
        elif token.strip():
            _, _, _, oid, kind = token.split()
            name = os.fsdecode(next(tokens)).removeprefix(folder)
            history[-1][2].append((kind, oid, name))
    versions, observations, artifacts = {}, {}, {}
    total_bytes = 0
    with git_pipe('cat-file', '--batch') as batch:
        def read_blob(oid):
            nonlocal total_bytes
            time_left()
            batch.stdin.write(oid + b'\n')
            batch.stdin.flush()
            header = batch.stdout.readline(128).split()
            if len(header) != 3 or header[:2] != [oid, b'blob']:
                time_left()
                raise ValueError('missing or invalid Git STATE/ledger blob')
            size = int(header[2])
            total_bytes += size
            if not 0 <= size <= MAX_DOCUMENT or total_bytes > MAX_HISTORY_BYTES:
                raise ValueError('Git STATE/ledger history size limit reached')
            data = batch.stdout.read(size)
            if len(data) != size or batch.stdout.read(1) != b'\n':
                time_left()
                raise ValueError('truncated Git STATE/ledger blob')
            return data

        for revision, day, changes in reversed(history):
            for kind, oid, name in changes:
                source = f'{revision}:{folder}{name}'
                if name in meta_paths:
                    if kind == b'D':
                        current = {}
                    elif name == 'STATE.md':
                        current = state_topics(read_blob(oid).decode('utf-8'), prefix)
                    else:
                        current = ledger_topics(open_items.parse(read_blob(oid)), prefix)
                    previous = versions.get(name, {})
                    for row in current.keys() ^ previous.keys():
                        pointer = current.get(row) or previous[row]
                        observation = (day, f'{revision}:{folder}{pointer}')
                        observations[row] = max(observation, observations.get(row, observation))
                    versions[name] = current
                elif numbered_artifact(name, prefix)[0]:
                    artifacts[name] = max((day, source), artifacts.get(name, (day, source)))
    # --name-only can report a stat-only change when index refresh is disabled.
    # --numstat makes Git compare contents without rewriting its index.
    changed = git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--numstat',
                  '-z', head, '--', *paths[2:])
    dirty_artifacts = {os.fsdecode(row.split(b'\t', 2)[2]).removeprefix(folder)
                       for row in changed.split(b'\0') if row}
    if git('rev-parse', '--verify', 'HEAD').decode().strip() != head:
        raise ValueError('Git HEAD changed during scan')
    head_rows = versions.get('STATE.md', {}) | versions.get('OPEN-ITEMS.json', {})
    return observations, artifacts, head_rows, dirty_artifacts, 'first-parent Git HEAD history'


def current_artifacts(root, reports_groups, prefix):
    """Read only the metadata prefix of regular numbered Markdown, never an entire report."""
    def read_entries(fd, dirname, names):
        for i, name in enumerate(names):
            if i >= MAX_ENTRIES or time.monotonic() >= deadline:
                raise ValueError('numbered artifact traversal limit reached')
            path = f'{dirname}/{name}'
            lane, slug = numbered_artifact(path, prefix)
            if not lane or not name.lower().endswith('.md'):
                continue
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                continue
            with os.fdopen(os.open(name, FILE, dir_fd=fd), 'rb') as stream:
                if stamp(info) != stamp(os.fstat(stream.fileno())):
                    raise ValueError(f'{path}: changed before read')
                text = stream.read(4096).decode('utf-8', errors='replace')
                if stamp(info) != stamp(os.fstat(stream.fileno())):
                    raise ValueError(f'{path}: changed during read')
            slugs = set(match.casefold() for match in TOPIC_FIELD.findall(text))
            yield path, lane, slugs or ({slug} if slug else set()), activity_date(text)

    deadline = time.monotonic() + 10
    with directory('reports', root) as fd:
        names = [path[8:] for files in reports_groups.values() for path, _ in files if path.count('/') == 1]
        yield from read_entries(fd, 'reports', names)
    try:
        with directory('lanes', root) as fd, os.scandir(fd) as entries:
            yield from read_entries(fd, 'lanes', (entry.name for entry in entries))
    except FileNotFoundError as exc:
        if exc.filename != 'lanes':
            raise


def discover_topics(root, path, groups, rows, prefix):
    activity_error = None
    try:
        historical, artifact_dates, head_rows, dirty_artifacts, coverage = git_history(path, prefix)
    except (OSError, ValueError, OverflowError, RecursionError, StopIteration, subprocess.TimeoutExpired) as exc:
        historical, artifact_dates, head_rows, dirty_artifacts, coverage = {}, {}, None, set(), ''
        activity_error = 'Git history time limit reached' if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
    evidence, keys, by_lane, inferred, named, undated = (defaultdict(set) for _ in range(6))
    for row in rows.keys() | historical.keys():
        key = row.slug
        keys[key].update((row.label, *row.keys))
        for linked_lane in lane_mentions(' '.join(row.keys), prefix):
            by_lane[linked_lane.casefold()].add(key)
        if row.lane:
            inferred[key].add(row.lane)
        else:
            named[key].add(row.label.casefold())
        if row.date:
            evidence[key].add((row.date, rows.get(row) or historical[row][1]))
        if row in historical:
            evidence[key].add(historical[row])
        if row in rows and not row.date and (head_rows is None or row not in head_rows):
            undated[key].add(rows[row])
        if head_rows is not None and row in head_rows and row not in rows:
            undated[key].add(head_rows[row])
    artifacts = {name: (lane, slugs, date) for name, lane, slugs, date in current_artifacts(root, groups, prefix)}
    for name in artifact_dates.keys() - artifacts.keys():
        lane, slug = numbered_artifact(name, prefix)
        artifacts[name] = (lane, {slug} if slug else set(), None)
    for name, (lane, slugs, _) in artifacts.items():
        by_lane[lane].update(slugs)
        for key in slugs:
            named[key].add(key)
    for name, (lane, _, date) in artifacts.items():
        for key in by_lane[lane]:
            keys[key].update((lane, name))
            if date:
                evidence[key].add((date, name))
            if name in artifact_dates:
                evidence[key].add(artifact_dates[name])
            if (not date and name not in artifact_dates) or (
                    name in dirty_artifacts and (not date or (name in artifact_dates and date < artifact_dates[name][0]))):
                undated[key].add(name)
    result = {}
    for key in sorted(keys):
        last, source = max(evidence[key], default=(None, ''))
        reason = ''
        if (len(inferred[key]) > 1 and not named[key]) or len(named[key] - {key}) > 1:
            reason = 'ambiguous topic identity; use --topic to confirm'
        elif undated[key]:
            reason = 'undated evidence: ' + ', '.join(map(repr, sorted(undated[key])))
        elif not last:
            reason = 'no dated evidence'
        result[key] = (last, source, keys[key], reason)
    return result, coverage, activity_error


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
            items = open_items.parse(inputs[2]) if inputs[2] is not None else []
            refs.extend(item_references(items, prefix))
            if inputs[2] is None and re.search(r'\bOpen items:[ \t]*ledger\b', config, re.I):
                raise ValueError('required OPEN-ITEMS.json is missing')
            topics = [(open_items.text(key, 'topic', open_items.SLUG), dt.date.fromisoformat(date),
                       open_items.text(source, 'topic source')) for key, date, source in args.topic]
            if len({key.casefold() for key, _, _ in topics}) != len(topics):
                raise ValueError('duplicate topic')
            refs.extend((open_items.text(source, 'pin source'), open_items.text(key, 'pin key'))
                        for key, source in args.pin)
            groups, unknown_entries = reports(root, prefix)
            rows = state_topics(state, prefix) | ledger_topics(items, prefix)
            try:
                automatic, coverage, activity_error = discover_topics(root, root_path.absolute(), groups, rows, prefix)
            except (OSError, ValueError) as exc:
                automatic, coverage, activity_error = {}, '', str(exc)
            with root_directory(root_path) as current:
                if stamp(os.fstat(current)) != before or inputs != snapshot(current):
                    raise ValueError('root or reference inputs changed during scan')
    except (OSError, ValueError, RecursionError) as exc:
        print(f'Retirement inventory: not checked ({str(exc)!r}). No nominations or approval list.')
        print('Next: correct the scan error above.')
        print(NEXT_STEP)
        return 1

    print(f'Retirement audit (advisory, {today} UTC): {str(root_path.absolute())!r}')
    if not args.references_reviewed:
        print('Unknown: live and indirect references not confirmed; no nominations or approval list.')
    unknown_groups = {group for _, _, group in unknown_entries}
    print('Unknown entries:')
    if not unknown_entries:
        print('  none found')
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
    if not ranked or -ranked[0][0] <= REPORT_BYTES:
        print('  none found')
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
            if age >= OLD_REPORT_DAYS:
                old_small.append((key, files, f'{detail}; newest file {age} days old'))
    print(f'Old small groups (advisory, largest first, showing {min(len(old_small), OLD_GROUP_LIMIT)} of {len(old_small)}):')
    if not old_small:
        print('  none found')
    for key, files, detail in old_small[:OLD_GROUP_LIMIT]:
        consider(key, group_keys(key, files), detail)
    print('Topics and closed STATE rows:')
    if activity_error is not None:
        print(f'  Automatic topics: not checked ({activity_error!r})')
    else:
        print(f'  Activity sources: STATE, ledger, numbered reports/prompts; {coverage}.')
    overrides = {key.casefold(): (key, last, source) for key, last, source in topics}
    shown = False
    auto_slugs = automatic.keys() if activity_error is None else ()
    for slug in sorted(set(auto_slugs) | overrides.keys()):
        last, source, aliases, reason = automatic.get(slug, (None, '', (), ''))
        key = slug
        if slug in overrides:
            key, last, source = overrides[slug]
            aliases = (*aliases, *terms(source), *terms(re.sub(r':\d+(?::\d+)?$', '', source) or source))
            reason = ''
        if last and last > today:
            reason = f'future activity date {last} at {source!r}'
        if reason:
            print(f'- {key!r}: not checked ({reason})')
        elif (age := (today - last).days) > args.inactive_days:
            consider(key, (key, key.replace('-', ' '), *aliases),
                     f'{age} days since substantive work; last activity {last}; source {source!r}',
                     lambda: [f'  - Mark {key!r} retired; keep archive pointer to {source!r} and reactivation condition'])
        else:
            continue
        shown = True
    if not shown and not closed and activity_error is None:
        print('  none found')
    for key, source, keys in closed:
        group = ('numbered', prefix + key[len(prefix):])
        files = groups.get(group, [])
        consider(key, (key, *keys, *(term for path, _ in files for term in terms(path))), f'closed row at {source}',
                 lambda: [f'  - Archive {source} ({key!r}) to STATE-archive.md before trimming STATE'],
                 incomplete=group in unknown_groups)
    if args.references_reviewed:
        print('Exact-list approval checklist (not approval):')
        print('\n'.join(checklist) if checklist else '  none found (no candidates)')
        print('  Recheck live references and exact paths. For artifacts, add retained evidence and content hashes;')
        print('  archive first and verify the copy. Any deletion needs separate owner approval of the exact list.')
        print('  Changed evidence or files require a new list. This command never changes coordinator data.')
    else:
        print(NEXT_STEP)
    return 0 if args.references_reviewed else 1
