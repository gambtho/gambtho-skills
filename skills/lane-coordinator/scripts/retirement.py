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
                numbered = not group and re.match(rf'(?:{re.escape(prefix)})?([1-9][0-9]*)[-.]', entry.name, re.I)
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


def ledger_subject_refs(subject):
    if isinstance(subject, open_items.PullRequest):
        if follow := subject.after_merge:
            return (subject.pr, follow.task, follow.actor, follow.action)
        return (subject.pr,)
    if isinstance(subject, open_items.Owner):
        return (subject.key, subject.evidence)
    if isinstance(subject, open_items.Gate):
        return (subject,)
    return (subject.waiting, *subject.requires)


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
        refs = ledger_subject_refs(item.subject)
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
        cells = line.split('|')
        lane, _ = state_lane(cells[1], prefix) if not fence and line.startswith('|') else ('', '')
        if section not in {'open lanes', 'closed lanes'}:
            lane = ''
        source = f'STATE.md:{number}'
        pr_numbers = ' '.join(f'#{n}' for n in PR_URL.findall(line))
        if lane and (section == 'closed lanes' or (
                section == 'open lanes' and len(cells) == 7 and cells[3].strip().casefold() == 'closed')):
            closed.append((prefix + lane[len(prefix):], source, ROW_KEYS.findall(f'{line} {pr_numbers}')))
        else:
            references.append((source, f'{line} {pr_numbers} {lane}'))
    return closed, references


class ActivityRow(NamedTuple):
    kind: str
    label: str
    lane: str
    keys: tuple
    projects: tuple
    date: dt.date | None
    record: tuple
    text: str


ACTIVITY_DATE = re.compile(r'(?:^|[;|])\s*(?:Last activity|Last updated|Date):\s*(\d{4}-\d{2}-\d{2})\s*(?=$|[;|])', re.I | re.M)
REPO_NAME = open_items.REPO
PROJECT_NAME = rf'(?:{REPO_NAME}|{open_items.SLUG})'
PROJECT_FIELD = re.compile(rf'(?:^|[;|])[ \t]*(?:\*\*)?(?:Project|Repo(?:sitory)?):(?:\*\*)?[ \t]*`?'
                           rf'(?:https://github\.com/)?({PROJECT_NAME})(?![\w./-])', re.I)
GITHUB_REPO = re.compile(rf'https://github\.com/({REPO_NAME})(?![\w.-])', re.I)
REPO_REF = re.compile(rf'(?<![\w./-])({REPO_NAME})(?=#\d+)', re.I)
QUALIFIED_MENTION = re.compile(rf'(?<![\w./-])({REPO_NAME})(?![\w./-])', re.I)
REPO_ENTRY = re.compile(r'^(?P<repo>.+?)(?:\s*\((?P<alias>[^()]*)\))?$')
DECLARATION_SECTIONS = {'plans in flight', 'retired topics'}
PROJECT_SECTIONS = DECLARATION_SECTIONS | {'topics', 'projects'}
METADATA_BYTES = 4096
TASK_ID = rf'({open_items.SLUG})-([1-9][0-9]*)'
TASK_IN_CELL = re.compile(rf'(?<![\w./-]){TASK_ID}(?![\w./-])', re.I)
FILE_SUFFIX = re.compile(r'\.(?:md|markdown|json|ya?ml|txt|log|html)$', re.I)


class LaneHints(NamedTuple):
    projects: frozenset = frozenset()
    references: frozenset = frozenset()


def state_lane(cell, prefix):
    value = cell.strip(' `*')
    if re.fullmatch(rf'{re.escape(prefix)}[1-9][0-9]*', value, re.I):
        return value.casefold(), ''
    if task := re.fullmatch(TASK_ID, value, re.I):
        return f'{prefix}{task[2]}'.casefold(), task[1].casefold()
    return '', ''


def project_name(value):
    if not isinstance(value, str):
        return ''
    value = value.strip(' `*')
    if link := re.fullmatch(r'\[([^]]+)\]\([^)]+\)', value):
        value = link[1].strip(' `*')
    value = value.casefold().removeprefix('https://github.com/').removesuffix('.git')
    return value if re.fullmatch(PROJECT_NAME, value, re.I) else ''


def project_fields(text):
    return {project_name(value) for value in PROJECT_FIELD.findall(text) if not FILE_SUFFIX.search(value)} - {''}


def repo_entries(cell):
    # Split comma lists, not Markdown link targets or parenthesized aliases.
    for entry in re.split(r',\s*(?![^()]*\))', cell.strip()):
        match = REPO_ENTRY.fullmatch(entry.strip())
        if not match:
            continue
        name = project_name(match['repo'])
        # A Markdown link may end in ')' without having an alias.
        alias = match['alias'] or ''
        if '/' not in name:
            name, alias = project_name(entry.strip()), ''
        if '/' in name and not FILE_SUFFIX.search(name):
            yield name, alias_slug(alias)


def coordination_repos(config):
    names, aliases = set(), defaultdict(set)
    in_section, project_col, found, fence, comment = False, None, False, None, False
    for line in config.splitlines():
        if comment or '<!--' in line:
            comment = '-->' not in line
            continue
        if marker := re.match(r'^ {0,3}(`{3,}|~{3,})', line):
            if fence is None or marker[1].startswith(fence):
                fence = marker[1] if fence is None else None
            continue
        if fence:
            continue
        if line.startswith('#'):
            in_section = bool(re.fullmatch(r'## (?:Repos|Repositories|Repository)(?: \([^)]*\))?\s*', line, re.I))
            project_col = None
        if not in_section or not (line.lstrip().startswith('|') and line.rstrip().endswith('|')):
            continue
        found = True
        cells = [cell.strip() for cell in line.strip()[1:-1].split('|')]
        headers = [cell.casefold() for cell in cells]
        if headers[0] in {'repo', 'repository', 'repositories'}:
            project_col = next((headers.index(h) for h in ('project', 'lane project') if h in headers), None)
            continue
        for name, alias in repo_entries(cells[0]):
            names.add(name)
            if alias:
                aliases[alias].add(name)
            if project_col is not None and project_col < len(cells):
                if alias := alias_slug(cells[project_col]):
                    aliases[alias].add(name)
    return found, names, aliases


def activity_date(text):
    dates = []
    for value in ACTIVITY_DATE.findall(text):
        try:
            dates.append(dt.date.fromisoformat(value))
        except ValueError:
            continue
    return max(dates, default=None)


def alias_slug(label):
    return project_name(re.sub(r'\s+', '-', label.strip(' `*\"\'')).casefold()) if '/' not in label else ''


def lane_mentions(text, prefix):
    return re.findall(rf'(?<!\w){re.escape(prefix)}[1-9][0-9]*(?!\w)', text, re.I)


def state_activity(text, prefix):
    rows, section, fence, comment, task_columns = {}, '', None, False, ()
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
            task_columns = ()
        if line.startswith('|') and line.rstrip().endswith('|'):
            cells = tuple(cell.strip() for cell in line.strip()[1:-1].split('|'))
        elif section in PROJECT_SECTIONS | {'decisions in force', 'outcomes'} and (entry := re.match(r'^\s*[-*]\s+(\S.*)', line)):
            cells = (entry[1].strip(), '')
        else:
            continue
        lane, task_project = state_lane(cells[0], prefix) if section in {'open lanes', 'closed lanes'} else ('', '')
        if section in {'open lanes', 'closed lanes'} and cells[0].casefold() in {'lane', 'task', 'task id'}:
            task_columns = tuple(i for i, cell in enumerate(cells) if cell.casefold() in {'launch', 'task', 'task id', 'lane task'})
            continue
        if section in PROJECT_SECTIONS and len(cells) >= 2:
            kind = 'declaration' if section in DECLARATION_SECTIONS else 'plan'
            label = re.sub(r'^\[([^]]+)\]\([^)]+\)$', r'\1', cells[0]).strip(' `*')
            if label.casefold() in {'plan', 'topic', 'project'}:
                continue
        elif lane and len(cells) >= 2:
            kind = 'lane'
            label = cells[1].split(';', 1)[0].strip(' `*')
        elif section in {'decisions in force', 'outcomes'}:
            kind, label = 'state', cells[0]
        else:
            continue
        projects = project_fields(line)
        if not projects and not lane and re.fullmatch(REPO_NAME, label) and not FILE_SUFFIX.search(label):
            projects = {label}
        if not projects:
            projects = set(REPO_REF.findall(line) + GITHUB_REPO.findall(line))
        links = ROW_KEYS.findall(line) + lane_mentions(line, prefix) + [f'#{n}' for n in PR_URL.findall(line)]
        if lane:
            # Only structured task columns name launch projects; filenames or
            # other incidental '<word>-<number>' text do not.
            columns = task_columns or ((4,) if len(cells) == 5 else ())
            tasks = [task for i in columns if i < len(cells) for task in TASK_IN_CELL.findall(cells[i])]
            if task_project:
                projects.add(task_project)
                links.append(cells[0].strip(' `*'))
            for project, number_id in tasks:
                projects.add(project)
                links.append(f'{project}-{number_id}')
        elif not re.search(r'[a-z]', label, re.I) or label.startswith('<'):
            continue
        if not lane:
            source = re.search(r'\]\(([^)]+)\)', cells[1])
            path = source[1] if source else cells[1].strip('`')
            if re.fullmatch(r'(?:https://[^\s]+|[^\s]+\.md(?:#[^\s]+)?)', path):
                links.append(path.split('#', 1)[0])
        rows[ActivityRow(kind, label, lane, tuple(dict.fromkeys(links)),
                         tuple(sorted(projects)), activity_date(line), cells, '| ' + ' | '.join(cells))] = f'STATE.md:{number}'
    return rows


def waiting_task(subject):
    if isinstance(subject, open_items.Dependency):
        subject = subject.waiting
    if isinstance(subject, open_items.Gate):
        subject = subject.task
    return subject if isinstance(subject, open_items.Task) else None


def ledger_activity(items, prefix):
    rows = {}
    for item, (source, text) in zip(items, item_references(items, prefix)):
        # Only the waiting task can supply a lane identity. All typed targets,
        # including prerequisites and after-merge tasks, get the row's date.
        task = waiting_task(item.subject)
        lane = f'{prefix}{task.number}'.casefold() if task else ''
        projects = set()
        for ref in ledger_subject_refs(item.subject):
            if isinstance(ref, open_items.Gate):
                ref = ref.task
            if isinstance(ref, open_items.Task):
                projects.add(ref.project)
            elif isinstance(ref, open_items.PR):
                projects.add(ref.repo)
        rows[ActivityRow('ledger', item.topic or '', lane, tuple(ROW_KEYS.findall(text)),
                         tuple(sorted(projects)), None, item, text)] = source
    return rows


def numbered_lane(path, prefix):
    if path.startswith('lanes/') and path.count('/') != 1:
        return ''
    match = re.match(rf'(?:reports|lanes)/(?:{re.escape(prefix)})?([1-9][0-9]*)[-.]', path, re.I)
    return (prefix + match[1]).casefold() if match else ''


def metadata_file(path):
    return path.count('/') == 1 and path.lower().endswith(('.md', '.json'))


def record_fields(text):
    lines = iter(text.lstrip('\ufeff\n\r').splitlines())
    field_name = ''
    fields = defaultdict(list)
    for i, line in enumerate(lines):
        if line.strip() == '---' and i == 0:
            continue
        if field := re.fullmatch(r'([a-z][a-z_-]*):[ \t]*(.*)', line, re.I):
            field_name = field[1].casefold()
            fields[field_name].append(field[2])
        elif field_name == 'prs' and re.match(r'^\s*-\s+', line):
            fields[field_name].append(line)
        else:
            break
    return fields


def artifact_metadata(path, data, prefix):
    if path.lower().endswith('.json'):
        try:
            record = json.loads(data, object_pairs_hook=open_items.unique_keys)
        except (ValueError, RecursionError):
            return LaneHints(), None
        if not isinstance(record, dict):
            return LaneHints(), None
        objects = [record, *(record.get(key) for key in ('lane', 'task'))]
        projects = {project_name(obj.get(field)) for obj in objects if isinstance(obj, dict)
                    for field in ('project', 'repo', 'repository')} - {''}
        return LaneHints(frozenset(projects)), None
    text = data[:METADATA_BYTES].decode('utf-8', errors='replace')
    if len(data) > METADATA_BYTES:
        text = text.rpartition('\n')[0]
    date = activity_date(text)
    if path.startswith('lanes/') and re.fullmatch(rf'(?:{re.escape(prefix)})?[1-9][0-9]*\.record\.md',
                                                  path.split('/')[1], re.I):
        fields = record_fields(text)
        lane = numbered_lane(path, prefix)
        if any(value.strip(' `*\"\'').casefold() != lane for value in fields['lane']):
            return LaneHints(), date
        prs = '\n'.join(fields['prs'])
        projects = set(REPO_REF.findall(prs) + GITHUB_REPO.findall(prs))
        projects.update(project_name(value) for key in ('project', 'repo', 'repository') for value in fields[key])
        tasks = [task for key in ('task', 'task_id', 'task-id') for value in fields[key]
                 if (task := re.fullmatch(TASK_ID, value.strip(' `*\"\''), re.I))]
        projects.update(task[1] for task in tasks)
        references = [task[0] for task in tasks] + re.findall(r'#\d+', prs) + [f'#{n}' for n in PR_URL.findall(prs)]
        return LaneHints(frozenset(projects - {''}), frozenset(references)), date

    projects = set()
    scope_pending, fence = False, None
    for line in text.splitlines():
        if marker := re.match(r'^ {0,3}(`{3,}|~{3,})', line):
            if fence is None or marker[1].startswith(fence):
                fence = marker[1] if fence is None else None
            scope_pending = False
            continue
        if fence or not line.strip():
            continue
        scope = re.match(r'^\s*(?:#{1,6}\s+Scope(?:\s*:|\s*$)|Scope:)\s*', line, re.I)
        if scope and not line[scope.end():]:
            scope_pending = True
            continue
        if re.match(r'^\s*(?:\*\*)?(?:Project|Repo(?:sitory)?):', line, re.I):
            projects.update(project_fields(line))
        elif re.match(r'^\s*(?:\*\*)?Host:', line, re.I):
            projects.update(project_fields(line))
            if match := re.match(rf'^\s*(?:\*\*)?Host:(?:\*\*)?\s*[^\s:]+\s*(?:[:—–]| -)\s*`?({REPO_NAME})(?=[`\s.:]|$)', line, re.I):
                if not FILE_SUFFIX.search(match[1]):
                    projects.add(project_name(match[1]))
        elif scope or scope_pending:
            identity = line[scope.end():] if scope else line
            projects.update(project_fields(identity))
            if match := re.match(rf'^\s*(?:{re.escape(prefix)}[1-9][0-9]*\s*(?:[—–:]| -)\s*)?'
                                 rf'`?(?:https://github\.com/)?({REPO_NAME})(?=[`\s.:]|$)', identity, re.I):
                if not FILE_SUFFIX.search(match[1]):
                    projects.add(project_name(match[1]))
        scope_pending = False
    return LaneHints(frozenset(projects - {''})), date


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
        return {}, {}, None, set(), set(), 'no Git history'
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
            if directory_name == 'reports':
                paths.append(f':(top,glob,icase){glob_folder}{directory_name}/{start}*/**')
    # Paths still select commits. Diff the full selected commit so Git can pair
    # exact moves across the audit boundary, then discard unscoped entries.
    with git_pipe('log', '--first-parent', '--diff-merges=first-parent', '--no-show-signature',
                  '--full-diff', '--find-renames=100%', '--raw', '--no-abbrev', '-z',
                  '--format=%x1e%H%x00%ct', head, '--', *paths) as log:
        raw = log.stdout.read(MAX_HISTORY_PATH_BYTES + 1)
        if len(raw) > MAX_HISTORY_PATH_BYTES:
            raise ValueError('Git path history size limit reached')
    def scoped(raw_name):
        name = os.fsdecode(raw_name)
        if name.startswith(folder):
            name = name[len(folder):]
            if name in meta_paths or numbered_lane(name, prefix):
                return name
        return ''

    tokens = iter(raw.split(b'\0'))
    history = []
    for token in tokens:
        if token.startswith(b'\x1e'):
            revision = token[1:].decode('ascii')
            day = dt.datetime.fromtimestamp(int(next(tokens)), dt.timezone.utc).date()
            history.append((revision, day, []))
        elif token.strip():
            _, mode, old_oid, oid, kind = token.split()
            name = scoped(next(tokens))
            changes = history[-1][2]
            if kind == b'R100':
                if name:
                    changes.append((b'D', mode, oid, name))
                name = scoped(next(tokens))
                if name:
                    changes.append((b'A' if name in meta_paths else b'R', mode, oid, name))
            elif name and (name in meta_paths or old_oid != oid):
                changes.append((kind, mode, oid, name))
    versions, observations = {}, {}
    tracked_artifacts = set()
    artifact_versions = defaultdict(dict)
    total_bytes = 0
    with git_pipe('cat-file', '--batch-command') as batch:
        def request(op, oid):
            time_left()
            batch.stdin.write(op + b' ' + oid + b'\n')
            batch.stdin.flush()
            header = batch.stdout.readline(128).split()
            if len(header) != 3 or header[:2] != [oid, b'blob']:
                time_left()
                raise ValueError('missing or invalid Git activity blob')
            return int(header[2])

        def read_blob(oid, artifact=False):
            nonlocal total_bytes
            # Large reports still contribute their Git date via the lane, without loading the body.
            if artifact and request(b'info', oid) > MAX_DOCUMENT:
                return b''
            size = request(b'contents', oid)
            total_bytes += size
            if not 0 <= size <= MAX_DOCUMENT or total_bytes > MAX_HISTORY_BYTES:
                raise ValueError('Git activity history size limit reached')
            data = batch.stdout.read(size)
            if len(data) != size or batch.stdout.read(1) != b'\n':
                time_left()
                raise ValueError('truncated Git activity blob')
            return data

        for revision, day, changes in reversed(history):
            for kind, mode, oid, name in changes:
                source = f'{revision}{"^" if kind == b"D" else ""}:{folder}{name}'
                if name in meta_paths:
                    if kind == b'D':
                        current = {}
                    elif not mode.startswith(b'100'):
                        raise ValueError(f'{name}: not a regular file in history')
                    elif name == 'STATE.md':
                        current = state_activity(read_blob(oid).decode('utf-8'), prefix)
                    else:
                        current = ledger_activity(open_items.parse(read_blob(oid)), prefix)
                    previous = versions.get(name, {})
                    for row in current.keys() ^ previous.keys():
                        # For a removal, the change happened here but the record is in the parent.
                        added = row in current
                        pointer = current[row] if added else previous[row]
                        observation = (day, f'{revision}{"" if added else "^"}:{folder}{pointer}')
                        observations[row] = max(observation, observations.get(row, observation))
                    versions[name] = current
                else:
                    if kind == b'D':
                        tracked_artifacts.discard(name)
                        continue
                    if not mode.startswith(b'100'):
                        tracked_artifacts.discard(name)
                        continue
                    tracked_artifacts.add(name)
                    if kind == b'R':
                        continue
                    hints, date = (artifact_metadata(name, read_blob(oid, artifact=True), prefix)
                                   if metadata_file(name) else (LaneHints(), None))
                    # Keep the dates of distinct explicit identities separate. A
                    # later rewrite by a foreign repo is not declared activity.
                    previous, committed, explicit = artifact_versions[name].get(hints.projects, (LaneHints(), None, None))
                    dated = (date, source) if date else None
                    artifact_versions[name][hints.projects] = (
                        LaneHints(hints.projects, hints.references | previous.references),
                        max(committed or (day, source), (day, source)),
                        max(filter(None, (explicit, dated)), default=None))
    # --name-only can report a stat-only change when index refresh is disabled.
    # --numstat makes Git compare contents without rewriting its index.
    changed = git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--numstat',
                  '-z', head, '--', *paths[2:])
    dirty_artifacts = {os.fsdecode(row.split(b'\t', 2)[2]).removeprefix(folder)
                       for row in changed.split(b'\0') if row}
    if git('rev-parse', '--verify', 'HEAD').decode().strip() != head:
        raise ValueError('Git HEAD changed during scan')
    head_rows = versions.get('STATE.md', {}) | versions.get('OPEN-ITEMS.json', {})
    return observations, artifact_versions, head_rows, dirty_artifacts, tracked_artifacts, 'first-parent Git HEAD history'


def current_artifacts(root, reports_groups, prefix):
    """Inspect numbered files without reading unbounded report bodies or following links."""
    def read_entries(fd, dirname, names):
        for i, name in enumerate(names):
            if i >= MAX_ENTRIES or time.monotonic() >= deadline:
                raise ValueError('numbered artifact traversal limit reached')
            path = f'{dirname}/{name}'
            if not numbered_lane(path, prefix):
                continue
            hints, date = LaneHints(), None
            if metadata_file(path):
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    if name.lower().endswith('.json'):
                        size = MAX_DOCUMENT if info.st_size <= MAX_DOCUMENT else 0
                    else:
                        size = METADATA_BYTES + 1
                    with os.fdopen(os.open(name, FILE, dir_fd=fd), 'rb') as stream:
                        if stamp(info) != stamp(os.fstat(stream.fileno())):
                            raise ValueError(f'{path}: changed before read')
                        hints, date = artifact_metadata(path, stream.read(size), prefix)
                        if stamp(info) != stamp(os.fstat(stream.fileno())):
                            raise ValueError(f'{path}: changed during read')
            yield path, (hints, date)

    deadline = time.monotonic() + 10
    with directory('reports', root) as fd:
        yield from read_entries(fd, 'reports', (path[8:] for files in reports_groups.values() for path, _ in files))
    try:
        with directory('lanes', root) as fd, os.scandir(fd) as entries:
            yield from read_entries(fd, 'lanes', (entry.name for entry in entries))
    except FileNotFoundError as exc:
        if exc.filename != 'lanes':
            raise


class ProjectNames:
    """Resolve only names declared in COORDINATION or current STATE."""

    def __init__(self, names, declared_aliases, rows):
        self.names = set(names)
        self.repos = defaultdict(set, {alias: set(repos) for alias, repos in declared_aliases.items()})
        for row in rows:
            if row.kind != 'declaration':
                continue
            # A declaration names the repo in its label or in a Repo field;
            # a linked plan path or an incidental PR elsewhere is not a declaration.
            label = row.label.split(';', 1)[0]
            repos = list(repo_entries(label))
            repos.extend((name, '') for name in project_fields(row.text) if '/' in name)
            if not repos:
                repos = [(name, '') for name in qualified_mentions(label)]
            for name, alias in repos:
                self.names.add(name)
                if alias:
                    self.repos[alias].add(name)
        for name in self.names:
            self.repos[name.split('/')[1]].add(name)
        self.by_repo = defaultdict(set)
        for alias, targets in self.repos.items():
            if len(targets) == 1:
                self.by_repo[next(iter(targets))].update((alias, alias.replace('-', ' ')))
        choices = '|'.join(re.escape(alias).replace(r'\-', r'[-\s]+')
                           for alias in sorted(self.repos, key=lambda name: (-len(name), name)))
        self.mention_pattern = re.compile(rf'(?<![\w./-])(?:{choices})(?![\w/-]|\.[\w.-])', re.I) if choices else None

    def resolve(self, name):
        name = project_name(name) or alias_slug(name)
        return {name} if name in self.names else self.repos.get(name, set())

    def mentions(self, text):
        # Remove qualified names and links before looking up bare aliases, so
        # e.g. other-owner/repo does not match the alias of our-owner/repo.
        qualified = qualified_mentions(text)
        without_paths = re.sub(r'https?://[^\s`)>]+', ' ', text)
        without_paths = QUALIFIED_MENTION.sub(' ', without_paths)
        aliases = self.mention_pattern.findall(without_paths) if self.mention_pattern else ()
        return qualified | {alias_slug(alias) for alias in aliases}

    def aliases(self, key):
        return self.by_repo.get(key, ())


def qualified_mentions(text):
    return {project_name(name) for name in QUALIFIED_MENTION.findall(text) + GITHUB_REPO.findall(text)
            if not FILE_SUFFIX.search(name)} - {''}


class ProjectActivity(NamedTuple):
    dates: set
    keys: set
    lanes: set
    undated: set
    ambiguous: set


def discover_projects(root, path, groups, rows, prefix, catalog):
    error = None
    try:
        historical, history_files, head_rows, dirty_files, tracked_files, coverage = git_history(path, prefix)
    except (OSError, ValueError, OverflowError, RecursionError, StopIteration, subprocess.TimeoutExpired) as exc:
        historical, history_files, head_rows, dirty_files, tracked_files, coverage = {}, {}, None, set(), set(), ''
        error = 'Git history time limit reached' if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
    files = dict(current_artifacts(root, groups, prefix))
    all_rows = rows.keys() | historical.keys()
    all_files = {name for name in files.keys() | history_files.keys() | dirty_files if numbered_lane(name, prefix)}
    known_lanes = {row.lane for row in all_rows if row.kind == 'lane'}
    known_lanes.update(numbered_lane(name, prefix) for name in all_files)
    hints_by_row = {row: set(row.projects) | catalog.mentions(row.text) for row in all_rows}
    primary, ledger_hints = defaultdict(set), defaultdict(set)
    for name, (hints, _) in files.items():
        primary[numbered_lane(name, prefix)].update(hints.projects)
    for name, versions in history_files.items():
        for projects in versions:
            primary[numbered_lane(name, prefix)].update(projects)
    for row in all_rows:
        if row.kind == 'lane':
            primary[row.lane].update(hints_by_row[row])
        elif row.kind == 'ledger' and row.lane in known_lanes:
            ledger_hints[row.lane].add(waiting_task(row.record.subject).project)

    def classify(names):
        matches = [catalog.resolve(name) for name in names]
        projects = set().union(*(targets for targets in matches if len(targets) == 1))
        ambiguous = set().union(*(targets for targets in matches if len(targets) > 1 and not targets & projects))
        return projects, ambiguous

    lanes, uncertain = defaultdict(set), defaultdict(set)
    for lane in known_lanes:
        # Several declared repositories can share a lane. Only an ambiguous
        # alias, not two explicit names, is uncertain.
        lanes[lane], uncertain[lane] = classify(primary[lane])
        if not (lanes[lane] or uncertain[lane]):
            lanes[lane], uncertain[lane] = classify(ledger_hints[lane])

    result = {name: ProjectActivity(set(), set(), set(), set(), set()) for name in catalog.names}
    unattributed = set()
    for row in all_rows:
        pointer = rows.get(row) or (historical[row][1] if row in historical else '')
        linked = {lane.casefold() for lane in lane_mentions(' '.join(row.keys), prefix)}
        if row.kind == 'lane':
            projects, ambiguous = classify(hints_by_row[row])
            if not (row.projects or projects or ambiguous):
                projects, ambiguous = lanes[row.lane], uncertain[row.lane]
        else:
            projects, ambiguous = classify(hints_by_row[row])
            if row.kind != 'ledger':
                projects.update(set().union(*(lanes[lane] for lane in linked)))
                ambiguous.update(set().union(*(uncertain[lane] for lane in linked)))
            ambiguous -= projects
        if not projects or ambiguous:
            if row.kind == 'lane':
                unattributed.add(f'STATE.md {row.lane.upper()}')
            elif row.kind == 'ledger':
                unattributed.add(f'OPEN-ITEMS.json:{row.record.id}')
            else:
                unattributed.add(f'STATE.md plan: {row.label}')
        for key in projects | ambiguous:
            activity = result[key]
            activity.keys.update(row.keys)
            if key in ambiguous:
                activity.ambiguous.add(pointer)
                continue
            if row.lane and key in lanes[row.lane]:
                activity.lanes.add(row.lane)
                activity.keys.add(row.lane)
            if row.date:
                activity.dates.add((row.date, pointer))
            if row in historical:
                activity.dates.add(historical[row])
            if row in rows and not row.date and (head_rows is None or row not in head_rows):
                activity.undated.add(rows[row])
            if head_rows is not None and row in head_rows and row not in rows:
                activity.undated.add(head_rows[row])
    for name in all_files:
        lane = numbered_lane(name, prefix)
        committed_by_repo = {}
        versions = list(history_files.get(name, {}).values())
        if name in files:
            hints, date = files[name]
            versions.append((hints, None, (date, name) if date else None))
        if not versions:
            versions.append((LaneHints(), None, None))
        for hints, committed, explicit in versions:
            # Only an artifact without identity metadata inherits the lane.
            projects, ambiguous = classify(hints.projects) if hints.projects else (lanes[lane], uncertain[lane])
            if not projects or ambiguous:
                unattributed.add(name)
            for key in projects | ambiguous:
                activity = result[key]
                activity.keys.update((lane, name), hints.references)
                if key in ambiguous:
                    activity.ambiguous.add(name)
                    continue
                activity.lanes.add(lane)
                activity.dates.update(value for value in (committed, explicit) if value)
                if committed:
                    committed_by_repo[key] = max(committed[0], committed_by_repo.get(key, committed[0]))
                elif name in files and ((not explicit and name not in tracked_files) or
                        (name in dirty_files and (not explicit or explicit[0] <= committed_by_repo.get(key, dt.date.min)))):
                    activity.undated.add(name)
    return result, unattributed, coverage, error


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
            topics = [(open_items.text(key, 'topic', PROJECT_NAME), dt.date.fromisoformat(date),
                       open_items.text(source, 'topic source')) for key, date, source in args.topic]
            if len({key.casefold() for key, _, _ in topics}) != len(topics):
                raise ValueError('duplicate topic')
            refs.extend((open_items.text(source, 'pin source'), open_items.text(key, 'pin key'))
                        for key, source in args.pin)
            groups, unknown_entries = reports(root, prefix)
            rows = state_activity(state, prefix) | ledger_activity(items, prefix)
            has_table, repos, repo_aliases = coordination_repos(config)
            catalog = ProjectNames(repos, repo_aliases, rows if has_table else ())
            automatic, unattributed, coverage = {}, set(), ''
            activity_error = 'no declared repositories'
            if catalog.names:
                try:
                    automatic, unattributed, coverage, activity_error = discover_projects(
                        root, root_path.absolute(), groups, rows, prefix, catalog)
                except (OSError, ValueError) as exc:
                    activity_error = str(exc)
            overrides = {}
            for key, last, source in topics:
                identities = catalog.resolve(key)
                if not identities:
                    unattributed.add(f'--topic {key}')
                    continue
                if len(identities) > 1:
                    unattributed.add(f'--topic {key} (ambiguous; use owner/repo)')
                    continue
                canonical, = identities
                if canonical in overrides:
                    raise ValueError('duplicate topic (project aliases)')
                overrides[canonical] = key, last, source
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
    print('Declared projects:')
    if activity_error is not None:
        reason = activity_error if activity_error == 'no declared repositories' else repr(activity_error)
        print(f'  Automatic projects: not checked ({reason})')
    else:
        print(f'  Activity sources: STATE, ledger, numbered lane and report files; {coverage}.')
    shown = bool(unattributed)
    if unattributed:
        print(f'  unattributed: {len(unattributed)} (examples: {", ".join(map(repr, sorted(unattributed)[:3]))})')
    for canonical in sorted(catalog.names):
        activity = automatic.get(canonical, ProjectActivity(set(), set(), set(), set(), set()))
        last, source = max(activity.dates, default=(None, ''))
        key = canonical
        aliases = set(activity.keys) | {canonical, canonical.replace('-', ' ')} | set(catalog.aliases(canonical))
        reason = ''
        if canonical in overrides:
            alias, last, source = overrides[canonical]
            aliases.update((alias, *terms(source), *terms(re.sub(r':\d+(?::\d+)?$', '', source) or source)))
        elif activity_error:
            reason = 'incomplete activity history'
        elif not last or (today - last).days > args.inactive_days:
            for pointers, what in ((activity.ambiguous, 'ambiguous project evidence'),
                                   (activity.undated, 'undated evidence')):
                if pointers:
                    reason = f'{what}: ' + ', '.join(map(repr, sorted(pointers)[:3]))
                    break
            if not last and not reason:
                reason = 'no dated evidence'
        if last and last > today:
            reason = f'future activity date {last} at {source!r}'
        count = len(activity.lanes)
        lane_count = f'{count} lane' + ('' if count == 1 else 's')
        evidence = f'last activity {last or "unknown"}; source {repr(source) if source else "none"}; {lane_count}'
        if reason:
            print(f'- {key!r}: not checked ({reason}); {evidence}')
        else:
            age = (today - last).days
            detail = f'{age} days since substantive work; {evidence}'
            if age > args.inactive_days:
                consider(key, aliases, f'inactive; {detail}',
                         lambda: [f'  - Mark {key!r} retired; keep archive pointer to {source!r} and reactivation condition'])
            else:
                print(f'- {key!r}: active; {detail}')
        shown = True
    if not shown and activity_error is None:
        print('  none found')
    print('Closed STATE rows:')
    if not closed:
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
