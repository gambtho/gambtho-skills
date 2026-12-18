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

import open_items

MAX_ENTRIES = 10_000
MAX_DOCUMENT = 1024 * 1024
PR_URL = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)', re.I)
ROW_KEYS = re.compile(r'#\d+|\bO\d+\b|\breports/[^\s`|)\]<>]+', re.I)
REPORT_BYTES = 50_000_000
OLD_GROUP_LIMIT = 20
IDLE_DAYS = 90
HISTORY_SECONDS = 60
MAX_HISTORY_PATH_BYTES = 16 * MAX_DOCUMENT
MAX_HISTORY_BYTES = 512 * MAX_DOCUMENT
METADATA_BYTES = 4096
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


REPO_NAME = open_items.REPO
PROJECT_NAME = rf'(?:{REPO_NAME}|{open_items.SLUG})'
REPO_ENTRY = re.compile(r'^(?P<repo>.+?)(?:\s*\((?P<alias>[^()]*)\))?$')
REPO_REF = re.compile(rf'(?<![\w./-])({REPO_NAME})(?=#\d+)', re.I)
GITHUB_REPO = re.compile(rf'https://github\.com/({REPO_NAME})(?![\w.-])', re.I)
PROJECT_FIELD = re.compile(r'(?:^|[;|])[ \t]*(?:\*\*)?(?:Project|Repo(?:sitory)?):(?:\*\*)?[ \t]*([^;|]+)', re.I)
TASK_ID = rf'({open_items.SLUG})-([1-9][0-9]*)'
TASK_IN_CELL = re.compile(rf'(?<![\w./-]){TASK_ID}(?![\w./-])', re.I)
FILE_SUFFIX = re.compile(r'\.(?:md|markdown|json|ya?ml|txt|log|html)$', re.I)


def uncommented_lines(text):
    fence, comment = None, False
    for line in text.splitlines():
        if comment or '<!--' in line:
            comment = '-->' not in line
            continue
        if marker := re.match(r'^ {0,3}(`{3,}|~{3,})', line):
            if fence is None or marker[1].startswith(fence):
                fence = marker[1] if fence is None else None
            continue
        if not fence:
            yield line


def project_name(value):
    if not isinstance(value, str):
        return ''
    value = value.strip(' `*\"\'')
    if link := re.fullmatch(r'\[([^]]+)\]\([^)]+\)', value):
        value = link[1].strip(' `*')
    value = value.casefold().removeprefix('https://github.com/').removesuffix('.git')
    if '/' not in value:
        value = re.sub(r'\s+', '-', value)
    return value if re.fullmatch(PROJECT_NAME, value) else ''


def coordination_repos(config):
    names, aliases = set(), defaultdict(set)
    in_section, table, project_col = False, '', None
    for line in uncommented_lines(config):
        if line.startswith('#'):
            in_section = line.rstrip() == '## Repositories'
        if not in_section or not (line.strip().startswith('|') and line.rstrip().endswith('|')):
            table = ''
            continue
        cells = [cell.strip() for cell in line.strip()[1:-1].split('|')]
        headers = [cell.casefold() for cell in cells]
        if headers[0] in {'repo', 'repository', 'repositories'}:
            table = 'header'
            project_col = next((headers.index(h) for h in ('project', 'lane project') if h in headers), None)
            continue
        if table == 'header':
            table = 'rows' if all(re.fullmatch(r':?-{3,}:?', cell) for cell in cells) else ''
            continue
        if table != 'rows':
            continue
        # Split comma lists, not Markdown link targets or parenthesized aliases.
        for entry in re.split(r',\s*(?![^()]*\))', cells[0]):
            match = REPO_ENTRY.fullmatch(entry.strip())
            if not match:
                continue
            repo, alias = project_name(match['repo']), project_name(match['alias'])
            if '/' not in repo:
                repo, alias = project_name(entry), ''
            if '/' not in repo:
                continue
            names.add(repo)
            aliases[repo.split('/')[1]].add(repo)
            if alias and '/' not in alias:
                aliases[alias].add(repo)
            if project_col is not None and project_col < len(cells):
                if (alias := project_name(cells[project_col])) and '/' not in alias:
                    aliases[alias].add(repo)
    return names, aliases


def project_fields(text):
    return {project_name(value) for value in PROJECT_FIELD.findall(text) if not FILE_SUFFIX.search(value.strip(' `*'))} - {''}


def state_lane_hints(text, prefix):
    lanes = defaultdict(set)
    section, columns = '', None
    for line in uncommented_lines(text):
        if re.match(r'^#{1,6} ', line):
            section = line[3:].split(' (', 1)[0].strip().casefold() if line.startswith('## ') else ''
            columns = None
        if section not in {'open lanes', 'closed lanes'} or not (line.startswith('|') and line.rstrip().endswith('|')):
            continue
        cells = [cell.strip() for cell in line.strip()[1:-1].split('|')]
        label = cells[0].strip(' `*')
        if label.casefold() in {'lane', 'task', 'task id'}:
            columns = tuple(i for i, cell in enumerate(cells) if cell.casefold() in {'launch', 'task', 'task id', 'lane task'})
            continue
        names = project_fields(line) | set(REPO_REF.findall(line)) | set(GITHUB_REPO.findall(line))
        if number := re.fullmatch(rf'{re.escape(prefix)}([1-9][0-9]*)', label, re.I):
            lane = (prefix + number[1]).casefold()
        elif task := re.fullmatch(TASK_ID, label, re.I):
            lane = (prefix + task[2]).casefold()
            names.add(task[1])
        else:
            continue
        task_columns = columns if columns is not None else ((4,) if len(cells) == 5 else ())
        for i in task_columns:
            if i < len(cells):
                names.update(project for project, _ in TASK_IN_CELL.findall(cells[i]))
        lanes[lane].update(names)
    return lanes


def ledger_lane_hints(items, prefix):
    for item in items:
        subject = item.subject
        if isinstance(subject, open_items.Dependency):
            subject = subject.waiting
        if isinstance(subject, open_items.Gate):
            subject = subject.task
        if isinstance(subject, open_items.Task):
            yield (prefix + str(subject.number)).casefold(), (subject.project,)


def numbered_lane(path, prefix):
    if path.startswith('lanes/') and path.count('/') != 1:
        return ''
    match = re.match(rf'(?:reports|lanes)/(?:{re.escape(prefix)})?([1-9][0-9]*)[-.]', path, re.I)
    return (prefix + match[1]).casefold() if match else ''


def metadata_file(path):
    return path.count('/') == 1 and path.lower().endswith(('.md', '.json'))


def artifact_hints(path, data, prefix):
    if path.lower().endswith('.json'):
        try:
            record = json.loads(data, object_pairs_hook=open_items.unique_keys)
        except (ValueError, RecursionError):
            return set()
        if not isinstance(record, dict):
            return set()
        objects = [record, *(record.get(key) for key in ('lane', 'task'))]
        return {project_name(obj.get(field)) for obj in objects if isinstance(obj, dict)
                for field in ('project', 'repo', 'repository')} - {''}
    text = data[:METADATA_BYTES].decode('utf-8', errors='replace')
    if len(data) > METADATA_BYTES:
        text = text.rpartition('\n')[0]
    if path.startswith('lanes/') and path.casefold().endswith('.record.md'):
        fields = defaultdict(list)
        field_name = ''
        for i, line in enumerate(text.lstrip('\ufeff\n\r').splitlines()):
            if i == 0 and line.strip() == '---':
                continue
            if field := re.fullmatch(r'([a-z][a-z_-]*):[ \t]*(.*)', line, re.I):
                field_name = field[1].casefold()
                fields[field_name].append(field[2])
            elif field_name == 'prs' and re.match(r'^\s*-\s+', line):
                fields[field_name].append(line)
            else:
                break
        if any(value.strip(' `*\"\'').casefold() != numbered_lane(path, prefix) for value in fields['lane']):
            return set()
        prs = '\n'.join(fields['prs'])
        names = set(REPO_REF.findall(prs) + GITHUB_REPO.findall(prs))
        names.update(project_name(value) for key in ('project', 'repo', 'repository') for value in fields[key])
        names.update(task[1] for key in ('task', 'task_id', 'task-id') for value in fields[key]
                     if (task := re.fullmatch(TASK_ID, value.strip(' `*\"\''), re.I)))
        return names - {''}

    names, scope_pending = set(), False
    for line in uncommented_lines(text):
        if not line.strip():
            continue
        scope = re.match(r'^\s*(?:#{1,6}\s+Scope(?:\s*:|\s*$)|Scope:)\s*', line, re.I)
        if scope and not line[scope.end():]:
            scope_pending = True
            continue
        if host := re.match(r'^\s*(?:\*\*)?Host:(?:\*\*)?\s*[^\s:]+\s*(?:[:—–]| -)\s*', line, re.I):
            identity = line[host.end():]
        elif scope or scope_pending:
            identity = line[scope.end():] if scope else line
            identity = re.sub(rf'^\s*{re.escape(prefix)}[1-9][0-9]*\s*(?:[—–:]| -)\s*', '', identity, flags=re.I)
        else:
            identity = ''
        if match := re.match(rf'^\s*`?(?:https://github\.com/)?({REPO_NAME})(?=[`\s.:]|$)', identity, re.I):
            if not FILE_SUFFIX.search(match[1]):
                names.add(match[1])
        names.update(project_fields(identity or line))
        scope_pending = False
    return names


def historical_lane_hints(path, prefix):
    """Read historical identity, not dates, in one path log and one blob batch."""
    deadline = time.monotonic() + HISTORY_SECONDS
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(LC_ALL='C', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1', GIT_OPTIONAL_LOCKS='0')
    command = ['git', '-c', 'core.fsmonitor=false', '-C', str(path)]

    def time_left():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('Git history time limit reached')
        return remaining

    def git(*args, missing_repo=False, missing_head=False):
        result = subprocess.run([*command, *args], env=env, capture_output=True, timeout=time_left())
        if result.returncode:
            if missing_head and result.returncode == 1 and not result.stderr:
                return None
            if missing_repo and b'not a git repository' in result.stderr:
                return None
            raise ValueError(f'git {args[0]} failed')
        return result.stdout

    @contextmanager
    def git_pipe(*args):
        remaining = time_left()
        with subprocess.Popen([*command, *args], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            timer = threading.Timer(remaining, child.kill)
            timer.start()
            try:
                yield child
                child.stdin.close()
                status = child.wait(timeout=time_left())
                if status:
                    raise ValueError(f'git {args[0]} failed')
            except (OSError, ValueError):
                time_left()
                raise
            finally:
                timer.cancel()
                if child.poll() is None:
                    child.kill()
                timer.join()

    state, ledger, artifacts = defaultdict(set), defaultdict(set), defaultdict(set)
    location = git('rev-parse', '--is-shallow-repository', '--show-prefix', missing_repo=True)
    if location is None:
        raise ValueError('no Git repository for lane history')
    shallow, _, folder = os.fsdecode(location).partition('\n')
    folder = folder.removesuffix('\n')
    if shallow != 'false':
        raise ValueError('shallow Git history')
    revision = git('rev-parse', '--verify', '--quiet', 'HEAD', missing_head=True)
    if revision is None:
        raise ValueError('no Git HEAD for lane history')
    head = revision.decode().strip()
    meta_paths = ('STATE.md', 'OPEN-ITEMS.json')
    paths = [f':(top,literal){folder}{name}' for name in meta_paths]
    glob_folder = re.sub(r'([\\*?\[])', r'\\\1', folder)
    for directory_name in ('reports', 'lanes'):
        for start in ('[0-9]', f'{prefix}[0-9]'):
            paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*')
            if directory_name == 'reports':
                paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*/**')
    with git_pipe('log', '--first-parent', '--diff-merges=first-parent', '--no-show-signature', '--format=',
                  '--no-relative', '--no-renames', '--raw', '--no-abbrev', '-z', head, '--', *paths) as log:
        raw = log.stdout.read(MAX_HISTORY_PATH_BYTES + 1)
        if len(raw) > MAX_HISTORY_PATH_BYTES:
            raise ValueError('Git path history size limit reached')
    total_bytes, seen = 0, set()
    with git_pipe('cat-file', '--batch-command') as batch:
        def read_bytes(size):
            time_left()
            data = batch.stdout.read(size)
            if len(data) != size:
                raise ValueError('truncated Git attribution blob')
            return data

        def blob(oid, name):
            nonlocal total_bytes
            time_left()
            batch.stdin.write(b'contents ' + oid + b'\n')
            batch.stdin.flush()
            header = batch.stdout.readline(128).split()
            if len(header) != 3 or header[:2] != [oid, b'blob']:
                raise ValueError('missing or invalid Git attribution blob')
            size = int(header[2])
            total_bytes += size
            if size < 0 or total_bytes > MAX_HISTORY_BYTES:
                raise ValueError('Git attribution history size limit reached')
            # Numbered Markdown carries identity in its header. Read that header
            # even from large files, but charge every byte drained to the budget.
            markdown_header = name != 'STATE.md' and name.lower().endswith('.md')
            if size > MAX_DOCUMENT and not markdown_header:
                raise ValueError(f'{name}: Git attribution document size limit reached')
            length = min(size, METADATA_BYTES + 1) if markdown_header else size
            data = read_bytes(length)
            remaining = size - length
            while remaining:
                chunk = min(remaining, MAX_DOCUMENT)
                read_bytes(chunk)
                remaining -= chunk
            if read_bytes(1) != b'\n':
                raise ValueError('invalid Git attribution blob terminator')
            return data

        tokens = iter(raw.split(b'\0'))
        for token in tokens:
            if not token.strip():
                continue
            _, mode, _, oid, kind = token.split()
            name = os.fsdecode(next(tokens))
            if not name.startswith(folder):
                continue
            name = name[len(folder):]
            if kind == b'D' or not mode.startswith(b'100') or (name, oid) in seen:
                continue
            seen.add((name, oid))
            if name == 'STATE.md':
                for lane, hints in state_lane_hints(blob(oid, name).decode('utf-8'), prefix).items():
                    state[lane].update(hints)
            elif name == 'OPEN-ITEMS.json':
                for lane, hints in ledger_lane_hints(open_items.parse(blob(oid, name)), prefix):
                    ledger[lane].update(hints)
            elif numbered_lane(name, prefix):
                hints = artifact_hints(name, blob(oid, name), prefix) if metadata_file(name) else ()
                artifacts[name].add(frozenset(hints))
    if git('rev-parse', '--verify', 'HEAD').decode().strip() != head:
        raise ValueError('Git HEAD changed during scan')
    return state, ledger, artifacts


def current_lane_hints(root, groups, prefix):
    def entries(fd, dirname, names):
        for i, name in enumerate(names):
            if i >= MAX_ENTRIES or time.monotonic() >= deadline:
                raise ValueError('numbered artifact traversal limit reached')
            path = f'{dirname}/{name}'
            if not numbered_lane(path, prefix):
                continue
            hints = ()
            if '/' not in name:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
                markdown = path.lower().endswith('.md')
                if metadata_file(path):
                    if not markdown and info.st_size > MAX_DOCUMENT:
                        raise ValueError(f'{path}: attribution document size limit reached')
                    size = METADATA_BYTES + 1 if markdown else MAX_DOCUMENT
                    with os.fdopen(os.open(name, FILE, dir_fd=fd), 'rb') as stream:
                        if stamp(info) != stamp(os.fstat(stream.fileno())):
                            raise ValueError(f'{path}: changed before read')
                        hints = artifact_hints(path, stream.read(size), prefix)
                        if stamp(info) != stamp(os.fstat(stream.fileno())):
                            raise ValueError(f'{path}: changed during read')
            yield path, frozenset(hints)

    deadline = time.monotonic() + 10
    with directory('reports', root) as fd:
        # The report inventory already checked nested files without following links.
        yield from entries(fd, 'reports', (path[8:] for files in groups.values() for path, _ in files))
    try:
        with directory('lanes', root) as fd, os.scandir(fd) as listing:
            yield from entries(fd, 'lanes', (entry.name for entry in listing))
    except FileNotFoundError as exc:
        if exc.filename != 'lanes':
            raise


def repository_lanes(root, path, groups, state, items, prefix, repos, aliases):
    history_state, ledger, artifacts = historical_lane_hints(path, prefix)
    for lane, hints in state_lane_hints(state, prefix).items():
        history_state[lane].update(hints)
    for lane, hints in ledger_lane_hints(items, prefix):
        ledger[lane].update(hints)
    for name, hints in current_lane_hints(root, groups, prefix):
        artifacts[name].add(hints)

    def resolve(hints):
        names = {project_name(value) for value in hints}
        candidates = [aliases[name] for name in names if name in aliases]
        matches = (names & repos) | {next(iter(group)) for group in candidates if len(group) == 1}
        ambiguous = any(not matches & group for group in candidates if len(group) > 1)
        return matches, ambiguous

    primary = defaultdict(set, {lane: set(hints) for lane, hints in history_state.items()})
    for name, versions in artifacts.items():
        primary[numbered_lane(name, prefix)].update(*versions)
    lanes = {lane: resolve(hints or ledger[lane]) for lane, hints in primary.items()}
    counts = {repo: 0 for repo in repos}
    for matches, _ in lanes.values():
        for repo in matches:
            counts[repo] += 1

    def unmatched(lane, hints):
        matches, ambiguous = resolve(hints) if hints else lanes[lane]
        return not matches or ambiguous

    unattributed = {f'STATE.md {lane.upper()}' for lane, hints in history_state.items() if unmatched(lane, hints)}
    unattributed.update(name for name, versions in artifacts.items()
                        if any(unmatched(numbered_lane(name, prefix), hints) for hints in versions))
    return counts, unattributed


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
            items = []
            if inputs[2] is not None:
                items = open_items.parse(inputs[2])
                refs.extend(item_references(items, prefix))
            elif re.search(r'\bOpen items:[ \t]*ledger\b', config, re.I):
                raise ValueError('required OPEN-ITEMS.json is missing')
            topics = [(open_items.text(key, 'topic', open_items.SLUG), dt.date.fromisoformat(date),
                       open_items.text(source, 'topic source')) for key, date, source in args.topic]
            if len({key.casefold() for key, _, _ in topics}) != len(topics):
                raise ValueError('duplicate topic')
            refs.extend((open_items.text(source, 'pin source'), open_items.text(key, 'pin key'))
                        for key, source in args.pin)
            groups, unknown_entries = reports(root, prefix)
            repos, aliases = coordination_repos(config)
            inventory_error = None
            counts, unattributed = {}, set()
            if repos:
                try:
                    counts, unattributed = repository_lanes(root, root_path.absolute(), groups, state, items,
                                                            prefix, repos, aliases)
                except (OSError, ValueError, RecursionError, StopIteration, subprocess.TimeoutExpired) as exc:
                    inventory_error = 'Git history time limit reached' if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
            with root_directory(root_path) as current:
                if stamp(os.fstat(current)) != before or inputs != snapshot(current):
                    raise ValueError('root or reference inputs changed during scan')
    except (OSError, ValueError, RecursionError) as exc:
        print(f'Retirement inventory: not checked ({str(exc)!r}). No nominations or approval list.')
        print('Next: correct the scan error above before continuing.')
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
        print('  not checked (see Unknown entries)' if unknown_groups else '  none found')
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
    if not old_small:
        unchecked = unknown_groups - {group for size, group in ranked if -size > REPORT_BYTES}
        print('  not checked (see Unknown entries)' if unchecked else '  none found')
    for key, files, detail in old_small[:OLD_GROUP_LIMIT]:
        consider(key, group_keys(key, files), detail)
    print('Declared repositories:')
    if not repos:
        print('  none found')
    for repo in sorted(repos):
        if inventory_error is None:
            count = counts[repo]
            print(f'- {repo!r}: {count} lane' + ('' if count == 1 else 's'))
        else:
            print(f'- {repo!r}: lane count not checked')
    if inventory_error is not None:
        print(f'  unattributed: not checked ({inventory_error!r}); lane counts unavailable')
    elif not repos:
        print('  unattributed: not checked (no declared repositories)')
    else:
        examples = ', '.join(map(repr, sorted(unattributed)[:3]))
        print(f'  unattributed: {len(unattributed)}' + (f' (examples: {examples})' if examples else ''))
    print('  activity: not checked (see #82)')

    print('Manual topics and closed STATE rows:')
    old_topics = [(key, (today - last).days, source) for key, last, source in topics if (today - last).days >= IDLE_DAYS]
    if not old_topics and not closed:
        print('  none found')
    for key, age, source in old_topics:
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
        print('\n'.join(checklist) if checklist else
              '  not checked (see Unknown entries)' if unknown_groups else '  none found')
        print('  Recheck live references and exact paths. For artifacts, add retained evidence and content hashes;')
        print('  archive first and verify the copy. Any deletion needs separate owner approval of the exact list.')
        print('  Changed evidence or files require a new list. This command never changes coordinator data.')
    else:
        print('Approval checklist: not checked (live and indirect references not confirmed)')
        print(NEXT_STEP)
    return 0 if args.references_reviewed else 1
