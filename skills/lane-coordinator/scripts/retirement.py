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

import morning
import open_items

MAX_ENTRIES = 10_000
MAX_DOCUMENT = 1024 * 1024
PR_URL = re.compile(r'https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)', re.I)
ROW_KEYS = re.compile(r'#\d+|\bO\d+\b|\breports/[^\s`|)\]<>]+', re.I)
REPORT_BYTES = 50_000_000
OLD_GROUP_LIMIT = 20
IDLE_DAYS = 90
PR_PAGE_SIZE = 100
PR_READ_LIMIT = 20
PR_READ_SECONDS = 45
PR_READ_TIMEOUT = 5
MAX_STATE_PR_REFS = 4096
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


REPO_NAME = open_items.REPO
PROJECT_NAME = rf'(?:{REPO_NAME}|{open_items.SLUG})'
REPO_ENTRY = re.compile(r'^(?P<repo>.+?)(?:\s*\((?P<alias>[^()]*)\))?$')
REPO_REF = re.compile(rf'(?<![\w./-])({REPO_NAME})(?=#\d+)', re.I)
GITHUB_REPO = re.compile(rf'https://github\.com/({REPO_NAME})(?![\w.-])', re.I)
PROJECT_FIELD = re.compile(r'(?:^|[;|])[ \t]*(?:\*\*)?(?:Project|Repo(?:sitory)?):(?:\*\*)?[ \t]*([^;|]+)', re.I)
TASK_ID = rf'({open_items.SLUG})-([1-9][0-9]*)'
TASK_IN_CELL = re.compile(rf'(?<![\w./-]){TASK_ID}(?![\w./-])', re.I)
FILE_SUFFIX = re.compile(r'\.(?:md|markdown|json|ya?ml|txt|log|html)$', re.I)
TASK_NAME = re.compile(TASK_ID, re.ASCII)
UUID_SUFFIX = r'[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}'
BRANCH_SUFFIX = re.compile(rf'(?:{UUID_SUFFIX}|[A-Za-z0-9]+)', re.ASCII)
DASHED_UUID_END = re.compile(rf'-{UUID_SUFFIX}$')
MD_LINK = re.compile(r'\[([^\]\n]+)\](?:\([^\)\n]*\)|\[[^\]\n]*\])')
STATE_LANE_NOTE = re.compile(r'^\s*[-*+]\s+([^\s:]+):?\s+(.*)$')
BARE_PR = re.compile(r'(?<![\w./#-])#([1-9][0-9]*)(?![\w/-])')
QUALIFIED_PR = re.compile(rf'(?<![\w./-])({REPO_NAME})#([1-9][0-9]*)(?!\w)'
                          rf'|https://github\.com/({REPO_NAME})/pull/([1-9][0-9]*)(?!\w)', re.I)


def uncommented_lines(text):
    fence, comment = None, False
    for line in text.splitlines():
        if not fence and (comment or '<!--' in line):
            parts, cursor = [], 0
            while True:
                if comment:
                    end = line.find('-->', cursor)
                    if end < 0:
                        break
                    cursor, comment = end + 3, False
                start = line.find('<!--', cursor)
                if start < 0:
                    parts.append(line[cursor:])
                    break
                parts.append(line[cursor:start])
                cursor, comment = start + 4, True
            line = ''.join(parts)
            if not line.strip():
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
    section, task_columns, pr_columns = '', None, ()
    for line in uncommented_lines(text):
        if re.match(r'^#{1,6} ', line):
            section = line[3:].split(' (', 1)[0].strip().casefold() if line.startswith('## ') else ''
            task_columns, pr_columns = None, ()
        if section not in {'open lanes', 'closed lanes'} or not (line.startswith('|') and line.rstrip().endswith('|')):
            continue
        cells = [cell.strip() for cell in line.strip()[1:-1].split('|')]
        label = cells[0].strip(' `*')
        if label.casefold() in {'lane', 'task', 'task id'}:
            headers = [cell.strip(' `*').casefold() for cell in cells]
            task_columns = tuple(i for i, cell in enumerate(headers) if cell in {'launch', 'task', 'task id', 'lane task'})
            pr_columns = tuple(i for i, cell in enumerate(headers) if cell in {'pr', 'prs'})
            continue
        names = project_fields(line)
        if number := re.fullmatch(rf'{re.escape(prefix)}([1-9][0-9]*)', label, re.I):
            lane = (prefix + number[1]).casefold()
        elif task := re.fullmatch(TASK_ID, label, re.I):
            lane = (prefix + task[2]).casefold()
            names.add(task[1])
        else:
            continue
        launch_columns = task_columns if task_columns is not None else ((4,) if len(cells) == 5 else ())
        for i in launch_columns:
            if i < len(cells):
                names.update(project for project, _ in TASK_IN_CELL.findall(cells[i]))
        for i in pr_columns:
            if i < len(cells):
                names.update(short_repo or url_repo for short_repo, _, url_repo, _ in QUALIFIED_PR.findall(cells[i]))
        lanes[lane].update(names)
    return lanes


def numbered_lane(path, prefix):
    if path.startswith('lanes/') and path.count('/') != 1:
        return ''
    match = re.match(rf'(?:reports|lanes)/(?:{re.escape(prefix)})?([1-9][0-9]*)[-.]', path, re.I)
    return (prefix + match[1]).casefold() if match else ''


def metadata_file(path):
    return path.count('/') == 1 and path.lower().endswith(('.md', '.json'))


def reject_json_constant(value):
    raise ValueError(f'invalid JSON constant: {value}')


def decode_evidence_json(data):
    """Keep enough shape to recognize records with duplicate keys, without trusting their fields."""
    duplicates = False

    def inspect(pairs):
        nonlocal duplicates
        obj = dict(pairs)
        if len(obj) != len(pairs):
            duplicates = True
            for key, value in pairs:
                if key == 'evidence' and isinstance(value, dict):
                    obj[key] = value
        return obj

    return json.loads(data, object_pairs_hook=inspect, parse_constant=reject_json_constant), duplicates


def artifact_hints(path, data, prefix, activity=None):
    # Unlike inventory hints, topic reference coverage must fail on unreadable metadata.
    require_decodable = activity is None
    if path.lower().endswith('.json'):
        evidence_file = activity is not None and path.startswith('reports/') and path.casefold().endswith('-evidence.json')
        try:
            if evidence_file:
                record, duplicates = decode_evidence_json(data)
            else:
                record = json.loads(data, object_pairs_hook=open_items.unique_keys,
                                    parse_constant=reject_json_constant if require_decodable else None)
                duplicates = False
        except (ValueError, RecursionError):
            if require_decodable:
                raise
            return set()
        if not isinstance(record, dict):
            return set()
        evidence = record.get('evidence') if evidence_file else None
        if duplicates:
            if isinstance(evidence, dict):
                activity.add_malformed_evidence(())
            return set()
        objects = [record, *(record.get(key) for key in ('lane', 'task'))]
        hints = {project_name(obj.get(field)) for obj in objects if isinstance(obj, dict)
                 for field in ('project', 'repo', 'repository')} - {''}
        if isinstance(evidence, dict):
            pr = evidence.get('pr')
            if isinstance(pr, str) and QUALIFIED_PR.fullmatch(pr):
                activity.add_refs(pr)
            elif not ('pr' not in evidence and isinstance(evidence.get('summary'), str) and evidence['summary'].strip()):
                activity.add_malformed_evidence(hints)
        elif activity is not None and path.startswith('lanes/') and path.casefold().endswith('-launch.json'):
            branch, task = record.get('branch'), record.get('name')
            if isinstance(task, str) and TASK_NAME.fullmatch(task) and isinstance(branch, str):
                stem = 'lane/' + task
                if branch == stem or (branch.startswith(stem + '-') and BRANCH_SUFFIX.fullmatch(branch[len(stem) + 1:])):
                    activity.add_launch(task, branch, record.get('controller_base'))
        return hints
    header = data[:METADATA_BYTES]
    if len(data) > METADATA_BYTES:
        header = header.rpartition(b'\n')[0]
    text = header.decode('utf-8', errors='strict' if require_decodable else 'replace')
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
        if activity is not None:
            activity.add_refs(prs)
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


@contextmanager
def historical_lane_hints(path, prefix, activity):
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

    def git(*args, missing_repo=False, missing_head=False, timeout=None):
        result = subprocess.run([*command, *args], env=env, capture_output=True,
                                timeout=time_left() if timeout is None else timeout)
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

    state, artifacts = defaultdict(set), defaultdict(set)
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
    paths = [f':(top,literal){folder}STATE.md']
    glob_folder = re.sub(r'([\\*?\[])', r'\\\1', folder)
    for directory_name in ('reports', 'lanes'):
        for start in ('[0-9]', f'{prefix}[0-9]'):
            paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*')
            if directory_name == 'reports':
                paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*/**')
    with git_pipe('log', '--root', '--first-parent', '--diff-merges=first-parent', '--no-show-signature', '--format=',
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
                text = blob(oid, name).decode('utf-8')
                activity.add_state(text, prefix)
                for lane, hints in state_lane_hints(text, prefix).items():
                    state[lane].update(hints)
            elif numbered_lane(name, prefix):
                hints = artifact_hints(name, blob(oid, name), prefix, activity) if metadata_file(name) else ()
                artifacts[name].add(frozenset(hints))
    yield state, artifacts
    # Pin HEAD across both the historical and worktree reads. The latter has its own deadline.
    if git('rev-parse', '--verify', '--quiet', 'HEAD', missing_head=True, timeout=5) != revision:
        raise ValueError('Git HEAD changed during scan')


def worktree_artifact_hints(fd, path, expected, prefix, activity=None):
    dirname, name = path.split('/', 1)
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if stamp(info) != expected:
        raise ValueError(f'{path}: changed since {dirname.removesuffix("s")} inventory')
    if not stat.S_ISREG(info.st_mode) or not metadata_file(path):
        return set()
    markdown = name.lower().endswith('.md')
    if not markdown and info.st_size > MAX_DOCUMENT:
        raise ValueError(f'{path}: attribution document size limit reached')
    size = METADATA_BYTES + 1 if markdown else MAX_DOCUMENT
    with os.fdopen(os.open(name, FILE, dir_fd=fd), 'rb') as stream:
        if stamp(os.fstat(stream.fileno())) != expected:
            raise ValueError(f'{path}: changed before read')
        hints = artifact_hints(path, stream.read(size), prefix, activity)
        if stamp(os.fstat(stream.fileno())) != expected:
            raise ValueError(f'{path}: changed during read')
    return hints


def current_lane_hints(root, groups, prefix, activity):
    def entries(fd, dirname, names):
        for i, (name, expected) in enumerate(names):
            if i >= MAX_ENTRIES or time.monotonic() >= deadline:
                raise ValueError('numbered artifact traversal limit reached')
            path = f'{dirname}/{name}'
            if not numbered_lane(path, prefix):
                continue
            if not stat.S_ISREG(expected[2]):
                continue
            hints = worktree_artifact_hints(fd, path, expected, prefix, activity) if '/' not in name else ()
            yield path, frozenset(hints)

    def lanes_snapshot():
        try:
            with directory('lanes', root) as fd, os.scandir(fd) as listing:
                before = stamp(os.fstat(fd))
                files = {}
                for i, entry in enumerate(listing):
                    if i >= MAX_ENTRIES or time.monotonic() >= deadline:
                        raise ValueError('numbered artifact traversal limit reached')
                    if numbered_lane(f'lanes/{entry.name}', prefix):
                        files[entry.name] = stamp(entry.stat(follow_symlinks=False))
                if stamp(os.fstat(fd)) != before:
                    raise ValueError('lanes: directory changed during scan')
                return before, files
        except FileNotFoundError as exc:
            if exc.filename != 'lanes':
                raise
            return None

    deadline = time.monotonic() + 10
    with directory('reports', root) as fd:
        # The report inventory already checked nested files without following links.
        yield from entries(fd, 'reports', ((path[8:], meta) for files in groups.values() for path, meta in files))
    initial = lanes_snapshot()
    if initial is not None:
        with directory('lanes', root) as fd:
            if stamp(os.fstat(fd)) != initial[0]:
                raise ValueError('lanes: directory changed during scan')
            yield from entries(fd, 'lanes', initial[1].items())
    if lanes_snapshot() != initial:
        raise ValueError('numbered lane entries changed during scan')


def numbered_reports(groups, prefix):
    return {path: meta for files in groups.values() for path, meta in files if numbered_lane(path, prefix)}


def unknown_numbered_reports(entries, prefix):
    return any(numbered_lane(name, prefix) for name, _, _ in entries)


def manual_topic_report_keys(root, groups, unknown, prefix, topics):
    """Keep positive report-to-topic links even when we can't rule out other ones."""
    keys = defaultdict(set)
    paths = numbered_reports(groups, prefix)
    incomplete = unknown_numbered_reports(unknown, prefix)
    deadline = time.monotonic() + 10
    try:
        with directory('reports', root) as fd:
            for path, expected in paths.items():
                if time.monotonic() >= deadline:
                    incomplete = True
                    break
                if not metadata_file(path):
                    continue
                try:
                    hints = worktree_artifact_hints(fd, path, expected, prefix)
                except (OSError, ValueError, RecursionError):
                    incomplete = True
                    continue
                for topic in hints & topics:
                    keys[topic].update((numbered_lane(path, prefix), *terms(path)))
        if not incomplete:
            latest, unknown = reports(root, prefix)
            incomplete = unknown_numbered_reports(unknown, prefix) or numbered_reports(latest, prefix) != paths
    except (OSError, ValueError, RecursionError):
        incomplete = True
    return keys, incomplete


def repository_lanes(root, path, groups, state, prefix, repos, aliases, activity):
    # Ledger task numbers are not coordinator lane IDs. The ledger is still
    # checked independently for reference protections on manual topics/files.
    with historical_lane_hints(path, prefix, activity) as (history_state, artifacts):
        for lane, hints in state_lane_hints(state, prefix).items():
            history_state[lane].update(hints)
        for name, hints in current_lane_hints(root, groups, prefix, activity):
            artifacts[name].add(hints)
        # Catch additions, deletions and post-read edits, including in report subdirectories.
        latest, unknown = reports(root, prefix)
        if unknown_numbered_reports(unknown, prefix):
            raise ValueError('unknown numbered report entries')
        if numbered_reports(latest, prefix) != numbered_reports(groups, prefix):
            raise ValueError('numbered report entries changed during scan')

    def resolve(hints):
        names = {project_name(value) for value in hints}
        candidates = [aliases[name] for name in names if name in aliases]
        matches = (names & repos) | {next(iter(group)) for group in candidates if len(group) == 1}
        ambiguous = any(not matches & group for group in candidates if len(group) > 1)
        return matches, ambiguous

    primary = defaultdict(set, {lane: set(hints) for lane, hints in history_state.items()})
    for name, versions in artifacts.items():
        primary[numbered_lane(name, prefix)].update(*versions)
    lanes = {lane: resolve(hints) for lane, hints in primary.items()}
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


class LanePRs:
    def __init__(self, repos, aliases):
        self.refs = {repo: set() for repo in repos}
        self.tasks = defaultdict(set)
        self.branches = defaultdict(set)
        self.numbered_refs = defaultdict(set)
        self.state_ref_overflow = set()
        self.malformed_pr_repos = set()
        self.aliases = aliases

    def task_repo(self, task):
        candidates = self.aliases.get(TASK_NAME.fullmatch(task)[1].casefold(), ())
        return next(iter(candidates)) if len(candidates) == 1 else None

    def add_launch(self, task, branch, controller_base):
        origin = controller_base.get('origin') if isinstance(controller_base, dict) else None
        if origin is None:
            repo = self.task_repo(task)
        elif isinstance(origin, str) and (match := re.fullmatch(
                rf'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)({REPO_NAME})/?', origin, re.I)):
            repo = match[1].casefold().removesuffix('.git')
        else:
            return
        if repo in self.refs:
            self.branches[repo].add(branch)

    def add_refs(self, text):
        for short_repo, short_number, url_repo, url_number in QUALIFIED_PR.findall(text):
            repo = (short_repo or url_repo).casefold()
            if repo in self.refs:
                self.refs[repo].add(short_number or url_number)

    def add_malformed_evidence(self, hints):
        scopes = set()
        for hint in hints:
            if hint in self.refs:
                scopes.add(hint)
            else:
                candidates = self.aliases.get(hint, ())
                scopes.add(next(iter(candidates)) if len(candidates) == 1 else None)
        # If we couldn't parse and unambiguously attribute it, any repo could be affected.
        self.malformed_pr_repos.add(scopes.pop() if len(scopes) == 1 else None)

    def add_state_numbers(self, label, text, lane_label):
        """A bare PR number is only a hint until its same-repo task branch agrees."""
        # A link label like [#123](...) is not a bare number; its target may be another repo.
        numbers = BARE_PR.findall(MD_LINK.sub(' ', text))
        if not numbers:
            return
        if TASK_NAME.fullmatch(label):
            tasks = {label}
        elif lane_label.fullmatch(label):
            tasks = {match[0] for match in TASK_IN_CELL.finditer(MD_LINK.sub(r'\1', text)) if self.task_repo(match[0])}
        else:
            return
        if len(tasks) == 1:
            task = tasks.pop()
            repo = self.task_repo(task)
            if repo is None or repo in self.state_ref_overflow:
                return
            refs = self.numbered_refs[repo]
            for number in numbers:
                pair = (number, task)
                if len(refs) >= MAX_STATE_PR_REFS and pair not in refs:
                    self.state_ref_overflow.add(repo)
                    refs.clear()
                    break
                refs.add(pair)

    def add_state(self, text, prefix, *, current=False):
        section, task_columns, pr_columns = '', (), ()
        lane_label = re.compile(rf'{re.escape(prefix)}[1-9][0-9]*', re.I)
        for line in uncommented_lines(text):
            if re.match(r'^#{1,6} ', line):
                section = line[3:].split(' (', 1)[0].strip().casefold() if line.startswith('## ') else ''
                task_columns, pr_columns = (), ()
            lane_table = section in {'tasks', 'open lanes', 'closed lanes'}
            # Bare number corroboration is limited to the current STATE snapshot.
            check_numbers = current and '#' in line
            if not line.startswith('|'):
                if check_numbers and (note := STATE_LANE_NOTE.fullmatch(line)):
                    self.add_state_numbers(note[1].strip(' `*'), note[2], lane_label)
                continue
            if not lane_table and not check_numbers:
                continue
            cells = [cell.strip() for cell in line.strip()[1:].rstrip('|').split('|')]
            label = MD_LINK.sub(r'\1', cells[0]).strip(' `*')
            if check_numbers:
                self.add_state_numbers(label, ' | '.join(cells[1:]), lane_label)
            if not lane_table:
                continue
            task = TASK_NAME.fullmatch(label)
            if label.casefold() in {'lane', 'task', 'task id'}:
                headers = [cell.strip(' `*').casefold() for cell in cells]
                task_columns = tuple(i for i, cell in enumerate(headers) if cell in {'launch', 'lane task', 'task id'})
                pr_columns = tuple(i for i, cell in enumerate(headers) if cell in {'pr', 'prs'})
            elif task or lane_label.fullmatch(label):
                tasks = {label} if task else set()
                for i in task_columns:
                    if i < len(cells):
                        ids = {match[0] for match in TASK_IN_CELL.finditer(MD_LINK.sub(r'\1', cells[i]))}
                        if len(ids) == 1:
                            tasks.update(ids)
                for task_name in tasks:
                    if repo := self.task_repo(task_name):
                        self.tasks[repo].add(task_name)
                for i in pr_columns:
                    if i < len(cells):
                        self.add_refs(cells[i])

    def matches(self, repo, number, branch, head_repo):
        """None means the branch matches, but the head repository can't be verified."""
        if str(number) in self.refs[repo]:
            return True
        if not branch.startswith('lane/'):
            return False
        task = branch.removeprefix('lane/')
        if uuid := DASHED_UUID_END.search(task):
            stem, suffix = task[:uuid.start()], uuid[0][1:]
        else:
            stem, _, suffix = task.rpartition('-')
        tasks, refs = self.tasks[repo], self.numbered_refs[repo]
        pr = str(number)
        if (branch in self.branches[repo] or task in tasks or (pr, task) in refs
                or ((stem in tasks or (pr, stem) in refs) and BRANCH_SUFFIX.fullmatch(suffix) is not None)):
            return None if head_repo is None else head_repo.casefold() == repo
        return False


PR_ACTIVITY_QUERY = '''query($owner:String!, $name:String!, $size:Int!) {
  repository(owner:$owner, name:$name) {
    pullRequests(first:$size, orderBy:{field:UPDATED_AT, direction:DESC}) {
      nodes { number headRefName headRepository { nameWithOwner } createdAt updatedAt mergedAt }
      pageInfo { hasNextPage }
    }
  }
}'''


def pr_time(value):
    moment = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise ValueError('timestamp lacks a timezone')
    return moment.astimezone(dt.timezone.utc)


def repository_activity(repo, lane_prs, budget, today, idle_days, reviewed):
    if None in lane_prs.malformed_pr_repos or repo in lane_prs.malformed_pr_repos:
        return 'not checked (malformed numbered PR evidence)'
    if repo in lane_prs.state_ref_overflow:
        return 'not checked (STATE PR evidence limit reached)'
    if not budget.request():
        return 'not checked (GitHub PR read budget reached)'
    owner, name = repo.split('/')
    try:
        raw = morning.run_read(['gh', 'api', 'graphql', '--hostname', 'github.com',
                                '-f', f'query={PR_ACTIVITY_QUERY}', '-f', f'owner={owner}',
                                '-f', f'name={name}', '-F', f'size={PR_PAGE_SIZE}'],
                               timeout=PR_READ_TIMEOUT, budget=budget,
                               environment={'GH_PROMPT_DISABLED': '1', 'GH_NO_EXTENSION_UPDATE_NOTIFIER': '1'})
    except morning.ObservationError as exc:
        detail = str(exc).casefold()
        if 'cannot start read command: filenotfounderror' in detail:
            reason = 'gh not installed'
        elif 'authentication' in detail or 'gh auth login' in detail:
            reason = 'gh not signed in or unauthorized'
        elif 'rate limit' in detail:
            reason = 'GitHub rate limit'
        elif re.search(r'timeout|network|connect|dial tcp|no such host|offline', detail):
            reason = 'GitHub unreachable or timed out'
        else:
            reason = 'GitHub PR read failed'
        return f'not checked ({reason})'
    try:
        data = json.loads(raw)
        if data.get('errors'):
            raise ValueError
        page = data['data']['repository']['pullRequests']
        nodes, more = page['nodes'], page['pageInfo']['hasNextPage']
        if (type(more) is not bool or not isinstance(nodes, list) or len(nodes) > PR_PAGE_SIZE
                or (more and len(nodes) != PR_PAGE_SIZE)):
            raise ValueError
        seen, newest, oldest, uncertain = set(), None, None, None
        for pr in nodes:
            number, branch = pr['number'], pr['headRefName']
            head = pr['headRepository']
            head_repo = None if head is None else head['nameWithOwner']
            updated = pr_time(pr['updatedAt'])
            dates = [pr_time(pr['createdAt']), updated]
            if pr['mergedAt'] is not None:
                dates.append(pr_time(pr['mergedAt']))
            latest = max(dates)
            if (type(number) is not int or number <= 0 or number in seen or not isinstance(branch, str)
                    or (head is not None and not re.fullmatch(REPO_NAME, head_repo))
                    or (oldest is not None and updated > oldest) or latest > updated):
                raise ValueError
            seen.add(number)
            oldest = updated
            matches = lane_prs.matches(repo, number, branch, head_repo)
            if matches is True:
                newest = max(newest or (latest, number), (latest, number))
            elif matches is None and uncertain is None:
                uncertain = latest
    except (AttributeError, KeyError, OverflowError, RecursionError, TypeError, ValueError):
        return 'not checked (incomplete or invalid GitHub PR data)'
    if uncertain is not None and (newest is None or uncertain >= newest[0]):
        return 'not checked (possible latest lane PR has an unknown head repository)'
    # An unseen update can only tie or fall below the last update on the page.
    if more and (newest is None or newest[0] == oldest):
        return f'not checked (latest lane PR not established in first {PR_PAGE_SIZE} PRs)'
    if newest is None:
        return 'no matching lane PR found'
    moment, number = newest
    date = moment.date()
    age = (today - date).days
    status = 'active' if age < idle_days else 'inactive'
    if status == 'inactive' and reviewed:
        status += ' (retirement candidate only)'
    return f'{date} UTC, https://github.com/{repo}/pull/{number}; {status}'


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
            old_topics = [(key, (today - last).days, source) for key, last, source in topics
                          if (today - last).days >= IDLE_DAYS]
            repos, aliases = coordination_repos(config)
            inventory_error = None
            counts, unattributed = {}, set()
            activity = LanePRs(repos, aliases)
            if repos:
                try:
                    if unknown_numbered_reports(unknown_entries, prefix):
                        raise ValueError('unknown numbered report entries')
                    counts, unattributed = repository_lanes(root, root_path.absolute(), groups, state,
                                                            prefix, repos, aliases, activity)
                except (OSError, ValueError, RecursionError, StopIteration, subprocess.TimeoutExpired) as exc:
                    inventory_error = 'Git history time limit reached' if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
                else:
                    activity.add_state(state, prefix, current=True)
            topic_keys, topic_incomplete = {}, False
            if old_topics:
                topic_keys, topic_incomplete = manual_topic_report_keys(
                    root, groups, unknown_entries, prefix, {key.casefold() for key, _, _ in old_topics})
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

    def consider(label, keys, detail, actions=None, incomplete=False, reference_error=None):
        if incomplete:
            print(f'- {label!r}: {detail}; unknown (see Unknown entries)')
            return
        hits = blockers(keys, refs)
        if hits:
            status = 'held by ' + ', '.join(map(repr, dict.fromkeys(hits)))
        elif reference_error:
            status = f'not checked ({reference_error})'
        elif not args.references_reviewed:
            status = 'unknown'
        else:
            status = 'candidate' if actions is not None else 'advisory only'
        print(f'- {label!r}: {detail}; {status}')
        if actions is not None and status == 'candidate':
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
    budget = morning.Budget(seconds=PR_READ_SECONDS + 5, queries=PR_READ_LIMIT)
    for repo in sorted(repos):
        if inventory_error is None:
            count = counts[repo]
            lanes = f'{count} lane' + ('' if count == 1 else 's')
            status = repository_activity(repo, activity, budget, today, args.repo_idle_days, args.references_reviewed)
        else:
            lanes = 'lane count not checked'
            status = 'not checked (lane evidence incomplete)'
        print(f'- {repo!r}: {lanes}; activity: {status}')
    if inventory_error is not None:
        print(f'  unattributed: not checked ({inventory_error!r}); lane counts unavailable')
    elif not repos:
        print('  unattributed: not checked (no declared repositories)')
    else:
        examples = ', '.join(map(repr, sorted(unattributed)[:3]))
        print(f'  unattributed: {len(unattributed)}' + (f' (examples: {examples})' if examples else ''))

    print('Manual topics and closed STATE rows:')
    if not old_topics and not closed:
        print('  none found')
    for key, age, source in old_topics:
        keys = (key, *terms(source), *terms(re.sub(r':\d+(?::\d+)?$', '', source) or source),
                *topic_keys.get(key.casefold(), ()))
        consider(key, keys, f'{age} days since substantive work; source {source!r}',
                 lambda: [f'  - Mark {key!r} retired; keep archive pointer to {source!r} and reactivation condition'],
                 reference_error='incomplete report-to-topic mappings' if topic_incomplete else None)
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
