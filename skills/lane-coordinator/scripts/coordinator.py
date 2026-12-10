#!/usr/bin/env python3
"""Coordinator routines: morning, eod, weekly, audit, watch and now.

morning/eod/weekly wrap `lane brief --json` and the shared morning.py checker for one
coordinator folder; audit is the drift check across one or more folders. This script
writes nothing itself except an explicitly requested --json-out file. The wrapped
morning.py writes what references/morning.md says: `morning` runs its sweep (advances
`.morning-last-run`); `eod` and `weekly` run `--check --no-save` (writes STATE-DRIFT
receipts, never the sweep stamp).

Exit codes: audit 0 = no rows, 1 = rows found or time budget reached;
routines 0 = rendered (not healthy),
1 = a required read failed; 2 = usage error or unreadable folder.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import difflib
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
REFS = HERE.parent / 'references'
HISTORY = re.compile(r'\b(retired|deleted|history|historical|formerly|replaced|archived?)\b', re.I)
FRICTION_FORMAT = re.compile(r'^- \d{4}-\d{2}-\d{2}: .+ · .+ · generic\? \([yn]\)\s*$')
FRICTION_DATE = re.compile(r'^-\s*(?:\*\*)?(?:(\d{4})-)?(\d{2})-(\d{2})\b')
UNTIL = re.compile(r'\buntil\s+(?:(\d{4})-)?(\d{1,2})-(\d{1,2})\b', re.I)
LAUNCH = re.compile(r'\blane\s+(?:--host\s+\S+\s+)?start\s')
PROMPT_NAME = re.compile(r'^(?:[A-Za-z]+(?:-[a-z]+)?-?\d+|\d+)(?:[-.].*)?\.md$')
PROMPT_HEADINGS = ('# Goal', '# Scope', '# Done when', '# Report location')
STATE_SECTIONS = ('Goal', 'Outcomes', 'Critical path', 'Open lanes', 'Needs the human', 'Decisions in force')
PLANS_HEADINGS = {'## Plans in flight', '## Plans in flight (required)'}
OVERLAY_FILES = ('AGENTS.md', 'COORDINATION.md', 'lanes/COMMON-RULES.md')
LANE_TOKEN = re.compile(r'(?:^|[;|&(`]|\b(?:if|then|elif|while|until|do|exec|command)\s+)'
                        r'\s*(?:[\w~./${}-]+/)?lane(?=\s)')
SHELL_WORD = re.compile(r'''\s*((?:"[^"\n]*"|'[^'\n]*'|<[\w /.-]+>|[^\s`"'|;&()<>#])+)''')
COMMAND_WORD = re.compile(r'[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*\Z')
LONG_FLAG = re.compile(r'--[\w][\w-]*\Z')
GLOBAL_VALUES = {'--home', '--host', '--harness'}
SKILL_PATH = re.compile(r'(?<![\w./:~])(?:[~/]|\$HOME/|\$\{HOME\}/|\.{1,2}/)[\w./@+%-]*'
                        r'(?<=/)lane-coordinator(?=/|[^\w.-]|$)')
SIMILAR = 0.85
MIN_WORDS = 8
FRICTION_DAYS = 14
LANE_REVIEW_DAYS = 7
PROMPT_DAYS = 7
AUDIT_SECONDS = 30
TIMEOUT = 60
REVIEW_PR_LIMIT = 200
STORE_DAYS = 7
SAFE_COMPONENT = re.compile(r'^[A-Za-z0-9_.-]+$')
WATCH_TIMEOUT = 1800
WATCH_RETRY_SECONDS = 30
WATCH_SUBPROCESS_GRACE_SECONDS = 600
WATCH_FAILURE_LIMIT = 3
WATCH_DEFAULT_HOURS = 6
WATCH_WAKE_STATES = frozenset(('ready', 'done', 'needs', 'question',
                               'stopped', 'failed', 'unknown'))
INCOMPLETE = re.compile(r'^#+ Failed queries|Activity unknown|- Failed queries: [1-9]', re.M)
LEGACY_ARCHIVE_TEXT = r'CLOSED-(?:\*|<month>|YYYY-MM|\d{4}-\d{2})\.md'
LEGACY_ARCHIVE = re.compile(LEGACY_ARCHIVE_TEXT, re.I)
ARCHIVE_VERBS = r'append|archive|copy|create|fold|migrate|move|put|save|store|write'
LEGACY_ARCHIVE_WRITE = re.compile(
    rf'\b(?:{ARCHIVE_VERBS})\b(?:[^.;\n]{{0,120}}?\b(?:to|into|in)\s+|\s+)[`"]?'
    rf'({LEGACY_ARCHIVE_TEXT})', re.I)
ARCHIVE_READ_ONLY = re.compile(
    rf'\b(?:read[- ]only|legacy history|migration input|never (?:{ARCHIVE_VERBS})|'
    rf'do not (?:{ARCHIVE_VERBS}))\b', re.I)


def load_morning():
    spec = importlib.util.spec_from_file_location('lane_morning', HERE / 'morning.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def load_asks():
    spec = importlib.util.spec_from_file_location('lane_asks', HERE / 'asks.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def read(path: pathlib.Path, budget: AuditBudget | None = None, *, errors: str = 'strict') -> str | None:
    try:
        if budget is None:
            return path.read_text(encoding='utf-8', errors=errors)
        budget.remaining()
        if not path.is_file():
            return None
        with path.open(encoding='utf-8', errors=errors) as stream:
            chunks = []
            while chunk := stream.read(65536):
                budget.remaining()
                chunks.append(chunk)
            return ''.join(chunks)
    except (OSError, UnicodeError):
        return None


def section(text: str, heading: str) -> list[tuple[int, str]]:
    """Lines (1-based number, text) under the first heading containing `heading`."""
    lines, inside, level = [], False, 0
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r'^(#{1,6})\s+(.*)', line)
        if match:
            if inside and len(match[1]) <= level:
                break
            if not inside and heading.lower() in match[2].lower():
                inside, level = True, len(match[1])
                continue
        if inside:
            lines.append((number, line))
    return lines


def year_date(year: str | None, month: str, day: str, today: dt.date) -> dt.date | None:
    try:
        date = dt.date(int(year) if year else today.year, int(month), int(day))
    except ValueError:
        return None
    if not year and date > today + dt.timedelta(days=183):
        date = date.replace(year=date.year - 1)
    return date


# ---------------------------------------------------------------- fleet file

def fleet_info(path: pathlib.Path | None) -> dict:
    info = {'path': str(path) if path else None, 'retired': [], 'floor_gib': None, 'filesystem': None,
            'writer': None, 'text': None, 'error': None, 'skill_pin': None}
    if path is None:
        return info
    text = read(path)
    if text is None:
        info['error'] = f'cannot read fleet file {path}'
        return info
    info['text'] = text
    for _, line in section(text, 'Retired'):
        if not line.lstrip().startswith('-'):
            continue
        names = re.findall(r'`([^`]+)`', line)
        if not names:
            bare = re.sub(r'^\s*-\s*', '', line).split(' (')[0].split(':')[0].strip()
            names = [bare] if bare else []
        info['retired'] += [' '.join(name.split()) for name in names if name.strip() and not name.startswith('<')]
    pin = re.search(r'^\s*(?:-\s+)?Pinned skill:\s*`([^`\n]+)`', text, re.M)
    if pin and not is_placeholder(pin[1]):
        info['skill_pin'] = normalized_path(pin[1])
    floor = re.search(r'Disk floor:\s*(\d+(?:\.\d+)?)\s*GiB(?:\s+free)?(?:\s+on\s+`?([^`\s.]+)`?)?', text)
    if floor:
        info['floor_gib'] = float(floor[1])
        info['filesystem'] = floor[2]
    writer = re.search(r'^Writer:\s*([^.\n]+)', text, re.M)
    info['writer'] = writer[1].strip() if writer else None
    return info


# ---------------------------------------------------------------- audit

def normalize(text: str) -> str:
    text = re.sub(r'[`*_\[\]()<>#|>]', ' ', text.lower())
    return ' '.join(re.sub(r'[^\w\s/.-]', ' ', text).split())


def sentences(text: str) -> list[tuple[int, str]]:
    """(line offset, sentence) for each sentence of at least MIN_WORDS words, by paragraph or bullet."""
    out, unit = [], []
    lines = text.splitlines()

    def flush():
        joined = ' '.join(part.strip() for _, part in unit)
        offset = unit[0][0] if unit else 0
        for piece in re.split(r'(?<=[.;!?])\s+(?=[A-Z`*(])', joined):
            words = normalize(piece).split()
            if len(words) >= MIN_WORDS:
                out.append((offset, ' '.join(words)))

    for number, line in enumerate(lines):
        stripped = line.strip()
        new_unit = not stripped or stripped.startswith(('-', '*', '#', '|', '1.', '2.', '3.', '4.', '5.'))
        if new_unit and unit:
            flush()
            unit = []
        if stripped and not stripped.startswith(('#', '|')):
            unit.append((number, re.sub(r'^\s*(?:[-*]|\d+\.)\s+', '', line)))
    if unit:
        flush()
    return out


def base_sentences() -> list[tuple[str, str, set]]:
    rows = []
    for name in ('base-rules.md', 'lane-rules.md'):
        text = read(REFS / name) or ''
        text = text.split('\n## Effort file', 1)[0]
        rows += [(name, sentence, set(sentence.split())) for _, sentence in sentences(text)]
    return rows


def copied(text: str, base: list[tuple[str, str, set]], budget: AuditBudget) -> list[tuple[int, str]]:
    hits = []
    for offset, sentence in sentences(text):
        budget.remaining()
        words = set(sentence.split())
        for name, candidate, cwords in base:
            if len(words & cwords) / max(len(words | cwords), 1) < 0.5:
                continue
            if difflib.SequenceMatcher(None, sentence, candidate, autojunk=False).ratio() >= SIMILAR:
                hits.append((offset + 1, name))
                break
    return hits


def ranges(numbers: list[int], gap: int = 3) -> list[tuple[int, int, int]]:
    """Group sorted line numbers into (first, last, count) runs."""
    groups: list[list[int]] = []
    for number in sorted(numbers):
        if groups and number - groups[-1][-1] <= gap:
            groups[-1].append(number)
        else:
            groups.append([number])
    return [(group[0], group[-1], len(group)) for group in groups]


def git_environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env['GIT_OPTIONAL_LOCKS'] = '0'
    return env


def filesystem_date(path: pathlib.Path) -> dt.date:
    try:
        modified = path.stat().st_mtime
    except OSError:
        modified = path.lstat().st_mtime
    return dt.datetime.fromtimestamp(modified, dt.timezone.utc).date()


class AuditExpired(Exception):
    pass


class AuditBudget:
    def __init__(self, seconds: float):
        self.seconds = seconds
        self.deadline = time.monotonic() + seconds

    def remaining(self) -> float:
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise AuditExpired
        return seconds

    def run(self, argv, *, timeout=TIMEOUT, **kwargs):
        remaining = self.remaining()
        try:
            return subprocess.run(argv, timeout=min(timeout, remaining), capture_output=True,
                                  stdin=subprocess.DEVNULL, check=False, **kwargs)
        except subprocess.TimeoutExpired:
            if remaining <= timeout:
                raise AuditExpired from None
            raise


def prompt_dates(root: pathlib.Path, budget: AuditBudget) -> dict[str, dt.date] | None:
    """One first-parent history scan per root. None means use filesystem ages."""
    git = ['git', '-C', str(root)]
    env = {**git_environment(), 'GIT_NO_LAZY_FETCH': '1'}
    try:
        repo = budget.run([*git, 'rev-parse', '--is-inside-work-tree', 'HEAD'], env=env)
    except OSError:
        return None
    if repo.stdout.splitlines()[:1] != [b'true']:
        return None
    if repo.returncode != 0:  # Unborn branch; prompts have no commit yet.
        return {}
    history = budget.run([*git, 'log', '--first-parent', '--diff-merges=first-parent',
                          '--relative', '--root', '--no-renames', '--name-only', '-z',
                          '--format=%x00%ct', '--', ':(glob)lanes/*.md'], env=env)
    if history.returncode != 0:
        raise OSError('could not read Git prompt history')
    dates: dict[str, dt.date] = {}
    when = None
    for item in history.stdout.split(b'\x00'):
        budget.remaining()
        if item.isdigit():
            when = dt.datetime.fromtimestamp(int(item), dt.timezone.utc).date()
        elif when and (name := item.removeprefix(b'\n')).startswith(b'lanes/'):
            dates.setdefault(os.fsdecode(name), when)
    return dates


def readable_archive(path: pathlib.Path, budget: AuditBudget) -> bool:
    try:
        if not path.is_file():
            return False
        with path.open(encoding='utf-8') as stream:
            while stream.read(65536):
                budget.remaining()
    except (OSError, UnicodeError):
        return False
    return True


def is_placeholder(value: str) -> bool:
    return bool(re.search(r'<[^>]+>', value))


def config_value(text: str, pattern: str) -> str | None:
    match = re.search(pattern, text, re.M)
    return match[1].strip() if match else None


def lane_prefix(root: pathlib.Path, coordination: str) -> str | None:
    try:
        config = json.loads(read(root / 'coordination.json') or '{}')
    except json.JSONDecodeError:
        config = {}
    prefix = config.get('lane_prefix') if isinstance(config, dict) else None
    value = prefix or config_value(coordination, r'\bLane prefix:\s*`?([A-Za-z][A-Za-z-]*)`?')
    return value if value and not value.startswith('<') else None


def state_budget(coordination: str, default: int, override: int | None) -> int:
    if override:
        return override
    value = config_value(coordination, r'STATE budget:\s*([\d,]+)\s*words')
    return min(default, int(value.replace(',', ''))) if value else default


def normalized_path(path: str) -> str:
    path = re.sub(r'^\$(?:HOME|\{HOME\})(?=/)', '~', path)
    return os.path.normpath(os.path.expanduser(path))


def script_files(root: pathlib.Path, bundled: dict, budget: AuditBudget) -> list[pathlib.Path]:
    paths = [root / name for name in bundled]
    scripts = root / 'scripts'
    if not scripts.is_symlink():
        for directory, _, names in os.walk(scripts):
            for name in names:
                budget.remaining()
                path = pathlib.Path(directory) / name
                if name in bundled or path.suffix in ('.sh', '.py') or os.access(path, os.X_OK):
                    paths.append(path)
    return sorted(path for path in paths if not path.is_symlink() and path.is_file())


def logical_lines(text: str):
    start, parts = 1, []
    for number, line in enumerate(text.splitlines(), 1):
        if not parts:
            start = number
        continued = line.rstrip().endswith('\\')
        parts.append(line.rstrip()[:-1] if continued else line)
        if not continued:
            yield start, ' '.join(parts)
            parts.clear()
    if parts:
        yield start, ' '.join(parts)


def shell_words(text: str, start: int):
    while token := SHELL_WORD.match(text, start):
        word = token[1]
        yield (word[1:-1] if word[0] in ('"', "'") and word[0] == word[-1] else word), token.end()
        start = token.end()


def shell_invocations(text: str):
    for match in LANE_TOKEN.finditer(text):
        words = [word for word, _ in shell_words(text, match.end())]
        if words:
            yield words


def launch_arguments(line: str):
    """Yield each new start's arguments, excluding follow-ups on existing launches."""
    for start in LAUNCH.finditer(line):
        end = start.end()
        for word, end in shell_words(line, end):
            if word == '--':
                break
            if word in ('--lookup', '--withdraw'):
                break
        else:
            yield line[start.end():end]
            continue
        if word == '--':
            yield line[start.end():end]


def invocations(text: str, kind: str):
    """Recognize literal examples, shell calls and Python argv lists; never run them."""
    if kind == 'python':
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and any(kw.arg == 'shell' and isinstance(kw.value, ast.Constant)
                                                  and kw.value.value is True for kw in node.keywords):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    for words in shell_invocations(node.args[0].value):
                        yield node.args[0].lineno, words
            if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
                words = [item.value if isinstance(item, ast.Constant) and isinstance(item.value, str)
                         else '<dynamic>' for item in node.elts]
                if pathlib.PurePath(words[0]).name == 'lane':
                    yield node.lineno, words[1:]
        return
    fenced = False
    for number, line in logical_lines(text):
        stripped = line.lstrip()
        if kind == 'doc' and stripped.startswith(('```', '~~~')):
            fenced = not fenced
            continue
        if stripped.startswith('#') or (kind == 'doc' and not fenced and mentions_history(line)):
            continue
        snippets = [line] if kind == 'shell' or fenced else re.findall(r'`([^`]+)`', line)
        if kind == 'doc':
            bare = re.sub(r'^(?:[-*]\s+)?(?:\$\s+)?', '', stripped)
            if not fenced and not bare.startswith('`') and LANE_TOKEN.match(bare):
                snippets.append(bare)
            elif fenced:
                snippets = [bare]
        for snippet in snippets:
            for words in shell_invocations(snippet):
                yield number, words


def mentions_history(line: str) -> bool:
    return bool(HISTORY.search(re.sub(r'`[^`]*`', '', line)))


class LaneHelp:
    def __init__(self, budget: AuditBudget):
        self.budget = budget
        self.executable = shutil.which('lane')
        self.notes: set[str] = set()
        self.cache: dict[tuple, tuple[str, set[str], set[str]]] = {}
        if self.executable is None:
            self.notes.add('lane command check skipped: lane is not installed (not on PATH)')

    def help(self, command: tuple[str, ...]) -> tuple[str, set[str], set[str]]:
        if command not in self.cache:
            shown = ' '.join(command)
            status, flags, children = 'unavailable', set(), set()
            try:
                result = self.budget.run([self.executable, *command, '--help'],
                                         text=True, errors='replace', timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            else:
                usage = re.search(r'^usage:[^\n]*(?:\n[ \t]+[^\n]+)*', result.stdout, re.M | re.I)
                if result.returncode == 0 and usage:
                    status = 'ok'
                    flags.update(re.findall(r'(?<![\w-])--[\w][\w-]*', usage[0]))
                    for line in result.stdout.splitlines():
                        option = re.match(r'^\s+(-[^\s].*?)(?:\s{2,}|$)', line)
                        if option:
                            flags.update(re.findall(r'(?<![\w-])--[\w][\w-]*', option[1]))
                    choices = re.search(r'^positional arguments:\s*\n\s+\{([\w,-]+)\}', result.stdout, re.M)
                    if choices:
                        children.update(choices[1].split(','))
                elif re.search(r'error:.*(?:expected a lane command|unknown command|invalid choice|'
                               r'unrecognized command|no such command)', result.stderr, re.I):
                    status = 'unknown'
            if status == 'unavailable':
                self.notes.add(f'lane command check incomplete: could not read `lane {shown} --help`')
            self.cache[command] = status, flags, children
        return self.cache[command]

    def problems(self, words: list[str]):
        if not self.executable:
            return
        # Do not forward host, registry, arguments or flags from a scanned file.
        while words and words[0].partition('=')[0] in GLOBAL_VALUES:
            words = words[1 if '=' in words[0] else 2:]
        if not words or not COMMAND_WORD.fullmatch(words[0]) or re.search(r'-\d+$', words[0]):
            return  # Dynamic commands and legacy project-number selectors are not subcommands.
        command, args = (words[0],), words[1:]
        while True:
            status, flags, children = self.help(command)
            shown = ' '.join(command)
            if status == 'unknown':
                yield f'unknown lane subcommand `{shown}`'
            if status != 'ok':
                return
            if children and args and COMMAND_WORD.fullmatch(args[0]):
                if args[0] not in children:
                    yield f'unknown lane subcommand `{shown} {args[0]}`'
                    return
                command, args = (*command, args[0]), args[1:]
            else:
                break
        before_separator = args[:args.index('--')] if '--' in args else args
        for flag in dict.fromkeys(arg.partition('=')[0] for arg in before_separator):
            if LONG_FLAG.fullmatch(flag) and flag not in flags:
                yield f'`lane {shown}` no longer lists `{flag}`'


class Audit:
    def __init__(self, today: dt.date, fleet: dict, stale: list[str], state_words: int | None,
                 prompt_days: int, budget: AuditBudget):
        self.budget = budget
        self.timed_out = False
        self.notes: list[str] = []
        self.today, self.fleet, self.state_words, self.prompt_days = today, fleet, state_words, prompt_days
        self.stale = sorted({' '.join(term.split()) for term in [*fleet['retired'], *stale] if term.strip()})
        self.stale_patterns = {term: re.compile(r'(?<![\w-])' + r'\s+'.join(map(re.escape, term.split()))
                                                + r'(?![\w-])') for term in self.stale}
        self.base = base_sentences()
        self.default_state_words = load_morning().WORD_BUDGETS['STATE']
        self.rows: list[dict] = []
        self.lane_help = LaneHelp(budget)
        self.cruft: dict[str, dict[str, None]] = {}
        self.bundled = {path.name: path.read_bytes() for path in HERE.iterdir() if path.is_file()}

    def add(self, where: str, line: int | str, check: str, owner: str, detail: str, key: str = ''):
        digest = hashlib.sha256(f'{check}|{where}|{key or detail}'.encode()).hexdigest()[:12]
        self.rows.append({'id': digest, 'file': where, 'line': line, 'check': check, 'owner': owner,
                          'detail': detail, 'repeat': False})

    def add_cruft(self, where: str, line: int, check: str, owner: str, detail: str, key: str = ''):
        self.add(where, line, check, owner, detail, key)
        self.cruft.setdefault(where, {})[detail] = None

    def maintenance(self, root: pathlib.Path, owner: str, overlay: dict):
        files = [(name, text or '', 'doc') for name, text in overlay.items()]
        for path in script_files(root, self.bundled, self.budget):
            self.budget.remaining()
            try:
                contents = path.read_bytes()
                text = contents.decode('utf-8')
            except (OSError, UnicodeError):
                continue
            if '\x00' in text:
                continue
            name = path.relative_to(root).as_posix()
            where = f'{root.name}/{name}'
            files.append((name, text, 'python' if path.suffix == '.py' else 'shell'))
            if path.name in self.stale:
                self.add_cruft(where, 1, 'stale-fact', owner, f'retired script name `{path.name}`')
            if path.name in self.bundled and contents != self.bundled[path.name]:
                self.add_cruft(where, 1, 'forked-script', owner,
                               f'differs from bundled `scripts/{path.name}`')
        pin = self.fleet['skill_pin']
        for name, text, kind in files:
            where = f'{root.name}/{name}'
            for number, line in logical_lines(text):
                self.budget.remaining()
                if kind == 'doc' and mentions_history(line):
                    continue
                for term, pattern in self.stale_patterns.items():
                    if pattern.search(line):
                        self.add_cruft(where, number, 'stale-fact', owner, f'names retired `{term}` as current',
                                       key=f'{term}:{line.strip()}')
                if pin:
                    for path in dict.fromkeys(SKILL_PATH.findall(line)):
                        if os.path.normpath(root.absolute() / normalized_path(path)) != pin:
                            self.add_cruft(where, number, 'skill-path', owner,
                                           f'`{path}` is not the fleet pin; point to the pinned skill')
            for number, words in invocations(text, kind):
                for detail in self.lane_help.problems(words):
                    self.add_cruft(where, number, 'stale-command', owner, detail)

    def run_root(self, root: pathlib.Path, owner: str):
        label = root.name
        rel = lambda path: f'{label}/{path.relative_to(root).as_posix()}'
        project = owner[:-len('-coord')] if owner.endswith('-coord') else owner
        overlay = {name: read(root / name, self.budget) for name in OVERLAY_FILES if (root / name).is_file()}
        coordination = overlay.get('COORDINATION.md') or ''
        state_path = root / 'STATE.md'
        state = read(state_path, self.budget)
        # Pointers, not copies.
        agents = overlay.get('AGENTS.md')
        if agents is None:
            self.add(f'{label}/AGENTS.md', 1, 'pointer', owner, 'missing AGENTS.md (the project overlay)')
        pointer_text = ' '.join(text or '' for text in overlay.values())
        for name in ('base-rules.md', 'lane-rules.md'):
            if name not in pointer_text:
                self.add(f'{label}/AGENTS.md', 1, 'pointer', owner, f'no pointer to the skill\'s {name}', key=name)
        for name, text in overlay.items():
            hits = copied(text or '', self.base, self.budget)
            for first, last, count in ranges([line for line, _ in hits]):
                sources = sorted({source for line, source in hits if first <= line <= last})
                where = f'{first}' if first == last else f'{first}-{last}'
                self.add(f'{label}/{name}', where, 'copy', owner,
                         f'{count} sentence(s) copy {", ".join(sources)}; point to it instead',
                         key=f'{name}:{count}:{",".join(sources)}')
        # Facts vs the fleet file's retired list.
        scanned = dict(overlay)
        if state is not None:
            scanned['STATE.md'] = state
        if (root / 'PEOPLE.md').is_file():
            scanned['PEOPLE.md'] = read(root / 'PEOPLE.md', self.budget)
        self.maintenance(root, owner, overlay)
        for name in ('STATE.md', 'PEOPLE.md'):
            for number, line in enumerate((scanned.get(name) or '').splitlines(), 1):
                self.budget.remaining()
                if HISTORY.search(line):
                    continue
                for term in self.stale:
                    if re.search(rf'(?<![\w-]){re.escape(term)}(?![\w-])', line):
                        self.add(f'{label}/{name}', number, 'stale-fact', owner,
                                 f'names retired `{term}` as current', key=f'{term}:{line.strip()}')
        # Read all current and legacy archive history. A missing archive is valid.
        archive_paths = []
        canonical = root / 'STATE-archive.md'
        if canonical.is_file():
            archive_paths.append(canonical)
        legacy = sorted(root.glob('CLOSED-*.md'))
        if len(legacy) > 100:
            self.add(rel(root), 1, 'archive', owner, 'archive coverage truncated: more than 100 CLOSED-*.md files')
            legacy = legacy[:100]
        archive_paths.extend(legacy)
        for path in archive_paths:
            self.budget.remaining()
            if not readable_archive(path, self.budget):
                self.add(rel(path), 1, 'archive', owner, f'unreadable archive history: {path.name}')
        for name, text in scanned.items():
            self.archive_writes(f'{label}/{name}', (text or '').splitlines(), owner)

        # Shape: STATE, prompts, launch lines.
        if state is None:
            self.add(rel(state_path), 1, 'state-shape', owner, 'missing or unreadable STATE.md')
        else:
            headings = [line for line in state.splitlines() if re.match(r'^#{1,3}\s', line) or line.startswith('**Goal')]
            missing = [name for name in STATE_SECTIONS
                       if not any(name.lower() in heading.lower() for heading in headings)]
            if PLANS_HEADINGS.isdisjoint(heading.rstrip() for heading in headings):
                missing.append('Plans in flight')
            if missing:
                self.add(rel(state_path), 1, 'state-shape', owner, 'missing sections: ' + ', '.join(missing),
                         key=','.join(missing))
            budget = state_budget(coordination, self.default_state_words, self.state_words)
            words = len(state.split())
            if words > budget:
                self.add(rel(state_path), 1, 'state-budget', owner, f'{words}/{budget} words', key='budget')
        prefix = lane_prefix(root, coordination)
        for name in ('STATE.md', 'COORDINATION.md', 'AGENTS.md'):
            text = scanned.get(name)
            for number, line in logical_lines(text or ''):
                self.budget.remaining()
                if HISTORY.search(line):
                    continue
                for launch in launch_arguments(line):
                    problems = []
                    if '--creation-id' not in launch:
                        problems.append('no `--creation-id`')
                    label_value = re.search(r'--label[\s=]+"?([^"\s`]+)', launch)
                    pattern = rf'{re.escape(prefix)}\d+' if prefix else r'[A-Za-z][A-Za-z-]*\d+'
                    if not label_value:
                        problems.append('no `--label`')
                    elif not is_placeholder(label_value[1]) and not re.fullmatch(pattern, label_value[1]):
                        problems.append(f'`--label {label_value[1]}` is not <prefix><n>' + (f' ({prefix}<n>)' if prefix else ''))
                    by = re.search(r'--by[\s=]+"?([^"\s`]+)', launch)
                    if not by:
                        problems.append('no `--by`')
                    elif not is_placeholder(by[1]) and by[1] != f'{project}-coord':
                        problems.append(f'`--by {by[1]}` is not `{project}-coord`')
                    if problems:
                        self.add(f'{label}/{name}', number, 'launch-line', owner, '; '.join(problems),
                                 key=normalize(line))
        # Loop health.
        friction_path = root / 'reports' / 'SKILL-FRICTION.md'
        friction = read(friction_path, self.budget)
        if friction is not None:
            bad, retired_section = [], False
            for number, line in enumerate(friction.splitlines(), 1):
                self.budget.remaining()
                heading = re.match(r'^#{1,6}\s+(.*)', line)
                if heading:
                    retired_section = 'retired' in heading[1].lower()
                    continue
                if retired_section or not line.startswith('- ') or re.match(r'^-\s*\**retired', line, re.I):
                    continue
                if not FRICTION_FORMAT.match(line):
                    bad.append(number)
                date = FRICTION_DATE.match(line)
                when = year_date(date[1], date[2], date[3], self.today) if date else None
                if when and (self.today - when).days > FRICTION_DAYS:
                    self.add(rel(friction_path), number, 'friction-age', owner,
                             f'{(self.today - when).days} days old and not retired', key=line.strip())
            if bad:
                shown = ', '.join(map(str, bad[:8])) + (', …' if len(bad) > 8 else '')
                self.add(rel(friction_path), bad[0], 'friction-format', owner,
                         f'{len(bad)} line(s) not in `- YYYY-MM-DD: what · wanted · generic? (y/n)` (lines {shown})',
                         key='format')
        self.temp_rules(scanned, label, owner)
        self.prompts(root, owner)

    def prompts(self, root: pathlib.Path, owner: str):
        prompts = []
        for path in (root / 'lanes').glob('*.md'):
            self.budget.remaining()
            if PROMPT_NAME.match(path.name) and not re.search(r'RULES|TEMPLATE|OVERLAY', path.name, re.I):
                prompts.append(path)
        if not prompts:
            return
        try:
            dates = prompt_dates(root, self.budget)
        except (OSError, subprocess.TimeoutExpired, ValueError, OverflowError):
            dates = {}  # Unknown dates are treated as current rather than skipped.
            self.notes.append(f'`{root}`: Git prompt history unavailable; treating prompts as current.')
        cutoff = self.today - dt.timedelta(days=self.prompt_days)
        for path in sorted(prompts):
            self.budget.remaining()
            name = path.relative_to(root).as_posix()
            try:
                changed = dates.get(name, self.today) if dates is not None else filesystem_date(path)
            except OSError:
                changed = self.today  # The unreadable prompt will be reported below.
            text = read(path, self.budget, errors='surrogateescape')
            if text is not None and re.search(r'[\x00\udc80-\udcff]', text):
                continue  # Not UTF-8 text.
            lines = (text or '').splitlines()
            where = f'{root.name}/{name}'
            self.archive_writes(where, lines, owner)
            if changed < cutoff:
                continue
            headings = {}
            for number, line in enumerate(lines, 1):
                self.budget.remaining()
                heading = line.strip()
                if heading in PROMPT_HEADINGS:
                    headings.setdefault(heading, number)
            absent = [heading for heading in PROMPT_HEADINGS if heading not in headings]
            if absent:
                self.add(where, 1, 'prompt-shape', owner, 'missing ' + ', '.join(f'`{h}`' for h in absent))
            elif list(headings) != list(PROMPT_HEADINGS):
                self.add(where, headings[PROMPT_HEADINGS[0]], 'prompt-shape', owner,
                         'the four headings are out of order')

    def archive_writes(self, where: str, lines: list[str], owner: str):
        # Legacy archives are read-only; check instructions, not archive contents.
        for number, line in enumerate(lines, 1):
            self.budget.remaining()
            if 'closed-' not in line.lower() or not (match := LEGACY_ARCHIVE_WRITE.search(line)):
                continue
            start = max(line.rfind(';', 0, match.start()), line.rfind('.', 0, match.start())) + 1
            end = min((pos for pos in (line.find(';', match.end()), line.find('.', match.end()))
                       if pos >= 0), default=len(line))
            if not ARCHIVE_READ_ONLY.search(line[start:end]):
                self.add(where, number, 'archive-write', owner,
                         f'directs a new write to {match[1]}; new entries belong in STATE-archive.md',
                         key=line.strip())

    def temp_rules(self, files: dict, label: str, owner: str):
        for name, text in files.items():
            for number, line in enumerate((text or '').splitlines(), 1):
                self.budget.remaining()
                for match in UNTIL.finditer(line):
                    date = year_date(match[1], match[2], match[3], self.today)
                    if date and date < self.today:
                        self.add(f'{label}/{name}', number, 'temp-rule', owner,
                                 f'temporary rule "{match[0]}" has passed ({date.isoformat()})', key=line.strip())

    def run_fleet(self):
        if self.fleet['error']:
            self.add(self.fleet['path'], 1, 'fleet', self.fleet['writer'] or 'fleet writer', self.fleet['error'])
        elif self.fleet['text'] is not None:
            self.temp_rules({pathlib.Path(self.fleet['path']).name: self.fleet['text']}, 'fleet',
                            self.fleet['writer'] or 'fleet writer')

    def lane_review(self, repo: str, owner: str):
        try:
            result = self.budget.run(['gh', 'pr', 'list', '-R', repo, '--state', 'open', '--search', 'lane review in:title',
                                      '--limit', str(REVIEW_PR_LIMIT), '--json', 'number,title,createdAt,url'], text=True)
            prs = json.loads(result.stdout) if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            prs = None
        if prs is None:
            self.add(repo, '-', 'lane-review', owner, 'unknown: could not list open PRs')
            return []
        if len(prs) >= REVIEW_PR_LIMIT:
            self.add(repo, '-', 'lane-review', owner, f'unknown: {REVIEW_PR_LIMIT}+ matching open PRs; coverage incomplete')
        found = [pr for pr in prs if re.search(r'lane review', pr.get('title', ''), re.I)]
        for pr in found:
            opened = dt.datetime.fromisoformat(pr['createdAt'].replace('Z', '+00:00')).date()
            age = (self.today - opened).days
            if age > LANE_REVIEW_DAYS:
                self.add(pr['url'], '-', 'lane-review', owner, f'open {age} days; read it, then merge or close it',
                         key=str(pr['number']))
        return found


def owner_for(root: pathlib.Path) -> str:
    name = root.name
    return (name[:-len('-local')] if name.endswith('-local') else name) + '-coord'


def mark_repeats(rows: list[dict], previous: pathlib.Path | None) -> str | None:
    if previous is None:
        return None
    try:
        old = json.loads(previous.read_text(encoding='utf-8'))
        ids = {row['id'] for row in old['rows']}
    except (OSError, ValueError, KeyError, TypeError):
        return f'previous audit {previous} unreadable; repeats unknown'
    for row in rows:
        row['repeat'] = row['id'] in ids
    return None


def render_rows(rows: list[dict]) -> str:
    if not rows:
        return 'No audit rows.'
    out = ['| Where | Check | Owner | Detail |', '|---|---|---|---|']
    for row in rows:
        where = f"{row['file']}:{row['line']}" if row['line'] != '-' else row['file']
        detail = row['detail'] + (' (**second week: goes to the human**)' if row['repeat'] else '')
        out.append(f"| `{where}` | {row['check']} | {row['owner']} | {detail.replace('|', '/')} |")
    repeats = sum(row['repeat'] for row in rows)
    out.append(f'\n{len(rows)} row(s); {repeats} repeat(s) from the previous audit.')
    return '\n'.join(out)


def run_audit(roots: list[pathlib.Path], args, today: dt.date) -> tuple[Audit, list[str]]:
    budget = AuditBudget(args.time_budget)
    notes = []
    fleet = fleet_info(args.fleet)
    audit = Audit(today, fleet, args.stale or [], args.state_words, args.prompt_days, budget)
    stage = 'the fleet file'
    try:
        budget.remaining()
        audit.run_fleet()
        for root in roots:
            stage = f'`{root}`'
            budget.remaining()
            owner = args.owner if args.owner and len(roots) == 1 else owner_for(root)
            audit.run_root(root, owner)
        if args.lane_review_repo:
            stage = 'open lane-review PRs'
            audit.lane_review(args.lane_review_repo, args.owner or owner_for(roots[0]))
        stage = 'repeat rows'
        budget.remaining()
        note = mark_repeats(audit.rows, args.previous)
        if note:
            notes.append(note)
        budget.remaining()
    except AuditExpired:
        audit.timed_out = True
        notes.append(f'Audit incomplete: {budget.seconds:g}s time budget reached at {stage}; showing partial results.')
    if not fleet['path']:
        notes.append('no --fleet given: retired names and tools limited to --stale')
    if not fleet['skill_pin']:
        notes.append('skill path check skipped: no Pinned skill path in fleet file')
    return audit, [*notes, *audit.notes, *sorted(audit.lane_help.notes)]


def write_json(path: pathlib.Path, document: dict):
    path.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')


# ---------------------------------------------------------------- watch

def watch_cursor_path(name: str) -> pathlib.Path:
    """Return the cache-only cursor file for one coordinator --by name."""
    cache = pathlib.Path(os.environ.get('XDG_CACHE_HOME') or pathlib.Path.home() / '.cache')
    slug = re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('.-') or 'coordinator'
    digest = hashlib.sha256(name.encode()).hexdigest()[:12]
    return cache / 'gambtho-skills' / 'coordinator-watch' / f'{slug}-{digest}.cursor'


def write_watch_cursor(path: pathlib.Path, cursor: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    try:
        temporary.write_text(cursor + '\n', encoding='utf-8')
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def short_need(row: dict) -> str:
    """One compact action hint from a lane status row."""
    attention = row.get('attention')
    card = row.get('card') if isinstance(row.get('card'), dict) else {}
    if attention == 'decision':
        question = card.get('question')
        return 'decision' + (f': {question}' if isinstance(question, str) and question else '')
    if attention == 'click':
        return 'open agent window'
    if attention == 'preparing':
        return 'wait for question card'
    if attention == 'unconfirmed':
        blocker = row.get('blocker')
        return 'inspect pane' + (f': {blocker}' if isinstance(blocker, str) and blocker else '')
    state = row.get('state')
    if state == 'done':
        return 'inspect report'
    if state == 'working':
        return 'no action now'
    if state == 'needs':
        return 'inspect stopped lane'
    return 'inspect status'


def one_line(value) -> str:
    text = ' '.join(str(value).split())
    text.encode('utf-8')
    return text


def watch_lines(rows: list, skipped: list | None = None) -> list[str]:
    lines = []
    for index, row in enumerate(rows):
        try:
            if not isinstance(row, dict) or any(
                    not isinstance(row.get(key), str) or not row[key].strip()
                    for key in ('lane', 'state')):
                raise ValueError('missing nonempty lane or state')
            lane = row['lane']
            state = row['state']
            task = row.get('task', '')
            if not isinstance(task, str):
                raise ValueError('task is not a string')
            label = row.get('label', '')
            if not isinstance(label, str):
                raise ValueError('label is not a string')
            label = label or lane
            if state not in WATCH_WAKE_STATES:
                continue
            lines.append(' | '.join((one_line(label), one_line(task),
                                     one_line(state), one_line(short_need(row)))))
        except (UnicodeError, TypeError, ValueError) as error:
            if skipped is not None:
                skipped.append({'index': index, 'reason': str(error)})
    return lines


def invalid_wait_cursor(error: str) -> bool:
    return bool(re.search(r'Cursor (?:not recognized|belongs to)', error, re.I))


def parse_wait_document(text: str) -> dict:
    """Parse the final JSON object, allowing human-readable lines before it."""
    decoder = json.JSONDecoder()
    for start in reversed([match.start() for match in re.finditer(r'\{', text)]):
        try:
            document, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(document, dict) and not text[end:].strip():
            return document
    raise json.JSONDecodeError('no final JSON object', text, 0)


def output_preview_bytes(value) -> str:
    raw = value if isinstance(value, bytes) else str(value or '').encode('utf-8', 'backslashreplace')
    return raw[:400].decode('utf-8', 'replace')


def record_wait_failure(cursor_path: pathlib.Path, result, reason: str, stderr,
                        skipped: list | None = None) -> str:
    stdout = output_preview_bytes(result.stdout)
    error = output_preview_bytes(result.stderr)
    returncode = result.returncode
    shown_code = returncode if returncode is not None else 'unknown'
    detail = (f'rc={shown_code} stdout[400]={json.dumps(stdout, ensure_ascii=True)} '
              f'stderr[400]={json.dumps(error, ensure_ascii=True)}')
    log_path = cursor_path.with_suffix('.failures.log')
    record = {'reason': reason, 'exit_code': returncode,
              'stdout': stdout, 'stderr': error}
    if skipped:
        record['skipped'] = skipped[:20]
    try:
        write_watch_cursor(log_path, json.dumps(record, ensure_ascii=True).rstrip('\n'))
    except OSError as exc:
        print(f'cannot save watch failure log {log_path}: {exc}', file=stderr)
        return detail
    return detail + f' log={log_path}'


def save_watch_cursor(path: pathlib.Path, cursor: str, stderr) -> bool:
    try:
        write_watch_cursor(path, cursor)
        return True
    except OSError as error:
        print(f'cannot save watch cursor {path}: {error}', file=stderr)
        return False


def run_watch(args, *, clock=time.monotonic, sleep=time.sleep, run=subprocess.run,
              env=None, stdout=sys.stdout, stderr=sys.stderr) -> int:
    """Persist lane-wait cursors and wake only after a later status change."""
    cursor_path = watch_cursor_path(args.by)
    try:
        cursor = cursor_path.read_text(encoding='utf-8').strip()
    except FileNotFoundError:
        cursor = ''
    except (OSError, UnicodeError) as error:
        print(f'cannot read watch cursor {cursor_path}: {error}', file=stderr)
        return 1
    first = not cursor
    recovering_cursor = False
    deadline = clock() + args.max_hours * 3600
    failures = 0
    failure_causes = []
    while True:
        left = deadline - clock()
        if left <= 0:
            print(f'watch stopped after {args.max_hours:g} hours; restart `coordinator.py watch`.', file=stdout)
            return 1
        timeout = 0 if first else max(1, min(WATCH_TIMEOUT, int(left)))
        command = ['lane', 'wait', '--all', '--by', args.by,
                   '--timeout', str(timeout), '--json']
        if cursor:
            command[5:5] = ['--cursor', cursor]
        grace = WATCH_SUBPROCESS_GRACE_SECONDS if first else WATCH_RETRY_SECONDS
        subprocess_timeout = max(0.001, min(left, timeout + grace))
        failure = None
        failure_detail = None
        try:
            result = run(command, capture_output=True, text=True, encoding='utf-8',
                         timeout=subprocess_timeout,
                         stdin=subprocess.DEVNULL, env=env, check=False)
            if result.returncode != 0:
                if cursor and invalid_wait_cursor(result.stderr):
                    print('watch cursor expired; taking a fresh cursor.', file=stdout)
                    cursor = ''
                    first = True
                    recovering_cursor = True
                    failures = 0
                    failure_causes.clear()
                    continue
                failure = f'lane wait exited {result.returncode}'
                failure_detail = record_wait_failure(cursor_path, result, failure, stderr)
            else:
                try:
                    document = parse_wait_document(result.stdout)
                    if not isinstance(document, dict):
                        raise ValueError('lane wait did not return an object')
                    next_cursor = document.get('cursor')
                    if not isinstance(next_cursor, str) or not next_cursor or \
                            next_cursor != next_cursor.strip() or '\0' in next_cursor or \
                            not isinstance(document.get('rows'), list):
                        raise ValueError('lane wait did not return a usable result')
                    next_cursor.encode('utf-8')
                    rows = document['rows']
                    skipped = []
                    lines = watch_lines(rows, skipped)
                    if skipped:
                        record_wait_failure(cursor_path, result,
                                            'skipped invalid changed rows', stderr, skipped)
                    if first and not recovering_cursor:
                        lines = []
                except (json.JSONDecodeError, RecursionError, UnicodeError, ValueError, TypeError):
                    failure = 'lane wait returned bad JSON'
                    failure_detail = record_wait_failure(cursor_path, result, failure, stderr)
        except subprocess.TimeoutExpired as error:
            failure = f'lane wait timed out after {subprocess_timeout:g} s'
            diagnostic = subprocess.CompletedProcess(command, None, error.stdout, error.stderr)
            failure_detail = record_wait_failure(cursor_path, diagnostic, failure, stderr)
        except UnicodeError as error:
            failure = 'lane wait returned bad JSON (output was not UTF-8)'
            diagnostic = subprocess.CompletedProcess(command, None,
                                                     getattr(error, 'object', b''), str(error))
            failure_detail = record_wait_failure(cursor_path, diagnostic, failure, stderr)
        except ValueError as error:
            failure = 'lane wait could not run (invalid arguments)'
            diagnostic = subprocess.CompletedProcess(command, None, '', str(error))
            failure_detail = record_wait_failure(cursor_path, diagnostic, failure, stderr)
        except OSError as error:
            failure = f'lane wait could not run ({error.__class__.__name__})'
            diagnostic = subprocess.CompletedProcess(command, None, '', str(error))
            failure_detail = record_wait_failure(cursor_path, diagnostic, failure, stderr)
        if failure:
            failures += 1
            failure_causes.append(failure)
            if failures >= WATCH_FAILURE_LIMIT:
                if len(set(failure_causes[-WATCH_FAILURE_LIMIT:])) == 1:
                    summary = f'{failure} three times'
                else:
                    summary = f'lane wait failed three times (last failure: {failure})'
                print(f'{summary}; check `lane status`.', end='', file=stdout)
                if failure_detail:
                    print(f' {failure_detail}', end='', file=stdout)
                print(file=stdout)
                return 1
            left = deadline - clock()
            if left > 0:
                sleep(min(WATCH_RETRY_SECONDS, left))
            continue
        failures = 0
        failure_causes.clear()
        if first:
            if recovering_cursor and lines:
                try:
                    for line in lines:
                        print(line, file=stdout)
                    stdout.flush()
                except (BrokenPipeError, OSError):
                    return 1
                if not save_watch_cursor(cursor_path, next_cursor, stderr):
                    return 1
                return 0
            if not save_watch_cursor(cursor_path, next_cursor, stderr):
                return 1
            cursor, first = next_cursor, False
            recovering_cursor = False
            continue
        if lines:
            try:
                for line in lines:
                    print(line, file=stdout)
                stdout.flush()
            except (BrokenPipeError, OSError):
                return 1
            if not save_watch_cursor(cursor_path, next_cursor, stderr):
                return 1
            return 0
        if not save_watch_cursor(cursor_path, next_cursor, stderr):
            return 1
        cursor = next_cursor


# ---------------------------------------------------------------- routines

def lane_brief(project: str) -> tuple[str, bool]:
    try:
        result = subprocess.run(['lane', 'brief', project, '--json'], capture_output=True, text=True,
                                timeout=TIMEOUT * 2, stdin=subprocess.DEVNULL, check=False)
        data = json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        return f'- {project}: unknown (lane brief failed: {error.__class__.__name__})', False
    counts = data.get('counts', {})
    text = ', '.join(f'{key} {value}' for key, value in counts.items())
    line = f'- {project}: {text or "no counts"}'
    unreachable = data.get('unreachable') or []
    if unreachable:
        line += f'; unreachable (tasks there unknown): {", ".join(map(str, unreachable))}'
    confirmed = result.returncode == 0 and not data.get('uncertain')
    if not confirmed:
        line += '; partly unconfirmed (lane brief exit %d)' % result.returncode
    move = data.get('next_to_move')
    if move:
        line += f"; next to move: {move.get('lane')} ({move.get('who')}: {move.get('why')})"
    return line, confirmed


def run_checker(root: pathlib.Path, mode: str) -> tuple[str, bool]:
    if not (root / 'coordination.json').is_file():
        return 'not checked: no coordination.json in this folder (see references/morning.md)', True
    command = [sys.executable, str(HERE / 'morning.py'), '--root', str(root)]
    if mode != 'morning':
        command += ['--check', '--no-save']
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=330,
                                stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f'unknown: morning.py did not finish ({error.__class__.__name__})', False
    output = result.stdout.strip() or '(no output)'
    if result.returncode != 0:
        first = (result.stderr.strip().splitlines() or [''])[0][:200]
        return f'unknown: morning.py exited {result.returncode} {first}\n{output}', False
    if INCOMPLETE.search(output):
        return f'unknown: some reads failed (see Failed queries)\n{output}', False
    return output, True


def disk_line(root: pathlib.Path, fleet: dict) -> str:
    target = pathlib.Path(fleet['filesystem']).expanduser() if fleet['filesystem'] and fleet['filesystem'].startswith(('/', '~')) else root
    try:
        free = shutil.disk_usage(target).free / 2**30
    except OSError as error:
        return f'unknown: cannot read free space on {target} ({error.__class__.__name__})'
    if fleet['floor_gib'] is None:
        return f'{free:.0f} GiB free on {target}; no floor (no fleet file or no `Disk floor:` line), so not called healthy'
    flag = ' — below the floor: **Needs the human**' if free < fleet['floor_gib'] else ''
    return f'{free:.0f} GiB free on {target}; floor {fleet["floor_gib"]:.0f} GiB (fleet file){flag}'


def table_value(value: str) -> str | None:
    text = re.sub(r'\[([^]]+)\]\([^)]*\)', r'\1', value).strip().strip('`*_')
    if not text or re.search(r'^(?:none|n/?a|unset|<[^>]+>)$', text, re.I):
        return None
    return text


def valid_github_repo(value: str) -> bool:
    parts = value.split('/')
    return len(parts) == 2 and all(
        part not in ('.', '..') and SAFE_COMPONENT.fullmatch(part) for part in parts)


def coordination_repos(root: pathlib.Path) -> tuple[dict[str, pathlib.Path | None], list[str]]:
    """Resolve repository/store pairs from COORDINATION.md, with JSON overrides."""
    repos: dict[str, pathlib.Path | None] = {}
    notes: list[str] = []
    coordination = read(root / 'COORDINATION.md') or ''
    headers = []
    inside = False
    level = 0
    for line in coordination.splitlines():
        heading = re.match(r'^(#{1,6})\s+(.*)', line)
        if heading and not inside and 'repositor' in heading[2].lower():
            inside, level, headers = True, len(heading[1]), []
            continue
        if inside and heading and len(heading[1]) <= level:
            break
        if not inside or not line.lstrip().startswith('|'):
            continue
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if not headers:
            headers = [re.sub(r'[`*_]', '', cell).strip().lower() for cell in cells]
            continue
        if not cells or all(re.fullmatch(r':?-+:?', cell) for cell in cells):
            continue
        values = dict(zip(headers, cells))
        repo = table_value(values.get('repo', ''))
        if not repo or not valid_github_repo(repo):
            continue
        profile = table_value(values.get('review profile', ''))
        if profile:
            path = pathlib.Path(profile).expanduser()
            repos[repo] = path if path.is_absolute() else root / path
        else:
            repos[repo] = None

    try:
        config = json.loads(read(root / 'coordination.json') or '{}')
    except json.JSONDecodeError as error:
        return repos, [f'coordination.json is unreadable: {error.msg}']
    if not isinstance(config, dict):
        return repos, ['coordination.json is not an object']
    configured_paths = config.get('review_stores') or config.get('review_store_paths') or config.get('store_paths') or {}
    if isinstance(configured_paths, dict):
        for repo, value in configured_paths.items():
            if isinstance(repo, str) and valid_github_repo(repo) and isinstance(value, str):
                path = pathlib.Path(value).expanduser()
                repos[repo] = path if path.is_absolute() else root / path
    values = config.get('repos') or []
    if isinstance(values, list):
        for value in values:
            if isinstance(value, str):
                if valid_github_repo(value):
                    repos.setdefault(value, None)
                continue
            if not isinstance(value, dict):
                continue
            repo = value.get('repo') or value.get('name')
            if not isinstance(repo, str) or not valid_github_repo(repo):
                continue
            configured = value.get('review_store') or value.get('store_path') or value.get('review_profile')
            if isinstance(configured, str) and configured.strip():
                path = pathlib.Path(configured).expanduser()
                repos[repo] = path if path.is_absolute() else root / path
            else:
                repos.setdefault(repo, None)
    return repos, notes


def aliased_review_repo(repo: str, store_root: pathlib.Path) -> tuple[str, str | None]:
    try:
        aliases = json.loads(read(store_root / 'aliases.json') or '{}')
    except json.JSONDecodeError:
        return repo, 'aliases.json is not valid JSON'
    if not isinstance(aliases, dict):
        return repo, 'aliases.json is not an object'
    seen = []
    current = repo
    while current in aliases:
        if current in seen:
            return repo, 'review-store alias cycle'
        seen.append(current)
        target = aliases[current]
        parts = target.split('/') if isinstance(target, str) else []
        if len(parts) != 2 or any(not SAFE_COMPONENT.fullmatch(part) or part in ('.', '..') for part in parts):
            return repo, f'invalid review-store alias for {current}'
        current = target
    return current, None


def review_store_path(repo: str, configured: pathlib.Path | None) -> tuple[pathlib.Path, str | None]:
    if configured is not None:
        return configured, None
    store_root = pathlib.Path('~/.pi/pr-reviews').expanduser()
    identity, error = aliased_review_repo(repo, store_root)
    if error:
        return store_root / pathlib.Path(repo), error
    return store_root / pathlib.Path(identity), None


def store_commit_date(path: pathlib.Path) -> tuple[dt.datetime | None, str | None]:
    try:
        if not path.exists():
            return None, 'review store entry is missing'
        target = path.parent if path.is_file() else path
        spec = '.' if path.is_dir() else path.name
        result = subprocess.run(['git', '-C', str(target), 'log', '-1', '--format=%cI', '--', spec],
                                capture_output=True, text=True, timeout=TIMEOUT,
                                stdin=subprocess.DEVNULL, env=git_environment(), check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f'cannot read review store Git history ({error.__class__.__name__})'
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        return None, detail[0] if detail else 'cannot read review store Git history'
    value = result.stdout.strip()
    if not value:
        return None, 'review store entry has no Git history'
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00')), None
    except ValueError:
        return None, 'review store Git history returned an invalid date'


def merged_pull_requests(repo: str, cutoff: dt.date) -> tuple[list[dict], str | None]:
    try:
        result = subprocess.run(['gh', 'pr', 'list', '-R', repo, '--state', 'merged', '--search',
                                 f'merged:>={cutoff.isoformat()}', '--limit', str(REVIEW_PR_LIMIT),
                                 '--json', 'number,title,mergedAt,url'], capture_output=True,
                                text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return [], f'could not list merged PRs ({error.__class__.__name__})'
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()
        return [], detail[0] if detail else f'gh exited {result.returncode}'
    try:
        rows = json.loads(result.stdout or '[]')
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError
    except (json.JSONDecodeError, ValueError):
        return [], 'gh returned invalid merged-PR JSON'
    return rows, None


def review_store_row(owner: str, check: str, key: str, detail: str,
                     where: str = 'COORDINATION.md') -> dict:
    digest = hashlib.sha256(f'{check}|{where}|{key}'.encode()).hexdigest()[:12]
    return {'id': digest, 'file': where, 'line': 1, 'check': check,
            'owner': owner, 'detail': detail, 'repeat': False}


def private_review_store_check(root: pathlib.Path, today: dt.date) -> tuple[list[str], list[dict]]:
    repos, config_notes = coordination_repos(root)
    owner = owner_for(root)
    if not repos:
        note = 'not checked: no repositories in COORDINATION.md or coordination.json'
        return [note, *config_notes], [
            review_store_row(owner, 'review-store-unknown', config_note, config_note,
                             'coordination.json')
            for config_note in config_notes
        ]
    cutoff = today - dt.timedelta(days=STORE_DAYS)
    lines = []
    rows = [review_store_row(owner, 'review-store-unknown', note, note, 'coordination.json')
            for note in config_notes]
    for repo, configured in sorted(repos.items()):
        path, alias_error = review_store_path(repo, configured)
        commit, store_error = store_commit_date(path)
        prs, gh_error = merged_pull_requests(repo, cutoff)
        count = len(prs)
        pr_text = f'{count} PR{ "" if count == 1 else "s" } merged since {cutoff.isoformat()}'
        commit_text = f'last commit {commit.date().isoformat()}' if commit else 'last commit unknown'
        errors = [error for error in (alias_error, store_error, gh_error) if error]
        if errors:
            detail = '; '.join(errors)
            lines.append(f'- `{repo}`: {commit_text}; {pr_text}; unknown: {detail}')
            rows.append(review_store_row(owner, 'review-store-unknown', repo, f'{repo}: {detail}'))
        elif prs and commit.date() < cutoff:
            detail = f'{pr_text}, but {commit_text} is older than {cutoff.isoformat()}'
            lines.append(f'- `{repo}`: {commit_text}; {pr_text}; **review-store-stale**')
            rows.append(review_store_row(owner, 'review-store-stale', repo, detail))
        else:
            lines.append(f'- `{repo}`: {commit_text}; {pr_text}; current')
    return [*config_notes, *lines], rows


def open_asks(root: pathlib.Path) -> tuple[list[dict], str | None]:
    state = read(root / 'STATE.md')
    if state is None:
        return [], 'unknown: no STATE.md'
    asks = load_asks()
    text = '\n'.join(line for _, line in section(state, 'Needs the human'))
    # An item that links to a lane row ("see W12") asks about that row's PRs.
    rows = {re.sub(r'[`*\[\]]', '', line.split('|')[1]).strip(): line
            for _, line in section(state, 'Open lanes') if line.startswith('|') and line.count('|') > 2}
    text += ''.join('\n' + rows[lane] for lane in dict.fromkeys(re.findall(r'\b([A-Za-z][A-Za-z-]*\d+)\b', text))
                    if lane in rows)
    refs = list(dict.fromkeys(match[0] for match in asks.REF.finditer(text)))
    bare = [f'#{n}' for n in dict.fromkeys(re.findall(r'(?<![\w/#])#(\d+)\b', text))]
    try:
        repos = json.loads(read(root / 'coordination.json') or '{}').get('repos') or []
    except (json.JSONDecodeError, AttributeError):
        repos = []
    default = repos[0] if len(repos) == 1 else None
    covered = {f'#{number}' for repo, number in (asks.parse_ref(ref, None) for ref in refs) if repo == default}
    return asks.run(refs + [ref for ref in bare if ref not in covered], default), None


def friction_lines(root: pathlib.Path, today: dt.date) -> list[str]:
    text = read(root / 'reports' / 'SKILL-FRICTION.md')
    if text is None:
        return ['none: no reports/SKILL-FRICTION.md']
    out, retired = [], False
    for number, line in enumerate(text.splitlines(), 1):
        heading = re.match(r'^#{1,6}\s+(.*)', line)
        if heading:
            retired = 'retired' in heading[1].lower()
        elif line.startswith('- ') and not retired and not re.match(r'^-\s*\**retired', line, re.I):
            date = FRICTION_DATE.match(line)
            when = year_date(date[1], date[2], date[3], today) if date else None
            age = f'{(today - when).days}d' if when else 'undated'
            generic = re.search(r'generic\? \(([yn])\)', line)
            out.append(f'- line {number} ({age}, generic {generic[1] if generic else "?"}): {line[2:][:140]}')
    return out or ['none open']


def coordinator_git_line(root: pathlib.Path) -> tuple[str, bool]:
    """Count commits against the local upstream without fetching or changing refs."""
    env = {**git_environment(), 'GIT_NO_LAZY_FETCH': '1'}

    def git(*args: str) -> subprocess.CompletedProcess:
        # Only inspect this folder's Git metadata, not an enclosing repository.
        return subprocess.run(['git', '--git-dir=.git', *args], cwd=root,
                              capture_output=True, text=True, errors='replace', timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL, env=env, check=False)

    try:
        try:
            (root / '.git').lstat()
        except FileNotFoundError:
            return 'not checked: coordinator folder is not a Git worktree', True
        branches = git('for-each-ref', '--format=%(HEAD) %(upstream)', 'refs/heads/')
        if branches.returncode != 0:
            return 'unknown: could not read the coordinator Git branches', False
        upstream = next((line[2:] for line in branches.stdout.splitlines() if line.startswith('* ')), '')
        if not upstream:
            return 'no upstream', True
        count = git('rev-list', '--count', '@{upstream}..HEAD', '--')
        ahead = count.stdout.strip()
        if count.returncode == 0 and ahead.isdecimal():
            return f'{ahead} unpushed commit{"" if ahead == "1" else "s"} (against local upstream)', True
        return 'unknown: could not count commits against the local upstream', False
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown: could not read coordinator Git history', False


def routine(args, mode: str) -> int:
    root = args.root
    if not root.is_dir():
        print(f'error: {root} is not a folder', file=sys.stderr)
        return 2
    today = args.today or utc_now().date()
    fleet = fleet_info(args.fleet)
    ok = True
    out = [f'# {mode} for {root.name}', f'Observed: {utc_now().isoformat().replace("+00:00", "Z")}']
    out.append('\n## Lane brief')
    if not args.project:
        out.append('not checked: no --project given')
    for project in args.project or []:
        line, confirmed = lane_brief(project)
        out.append(line)
        ok = ok and confirmed
    out.append('\n## Shared checker (morning.py ' + ('sweep' if mode == 'morning' else '--check --no-save') + ')')
    text, confirmed = run_checker(root, mode)
    out.append(text)
    ok = ok and confirmed
    if mode == 'eod':
        out.append('\n## Coordinator Git')
        line, confirmed = coordinator_git_line(root)
        out.append(line)
        ok = ok and confirmed
    out.append('\n## Disk')
    out.append(fleet['error'] or disk_line(root, fleet))
    out.append('\n## Open asks in STATE (re-checked live)')
    rows, note = open_asks(root)
    if note:
        out.append(note)
    elif not rows:
        out.append('none found in "Needs the human"')
    else:
        out.extend(load_asks().render(row) for row in rows)
        ok = ok and not any(row['reason'].startswith('unknown') for row in rows)
    if mode == 'weekly':
        audit, notes = run_audit([root], args, today)
        ok = ok and not audit.timed_out
        store_lines, store_rows = private_review_store_check(root, today)
        store_repeat_note = mark_repeats(store_rows, args.previous)
        out.append('\n## Audit')
        out.extend(notes)
        out.append(render_rows(audit.rows))
        out.append('\n## Private review store')
        if store_repeat_note:
            out.append(store_repeat_note)
        out.extend(store_lines)
        if store_rows:
            ok = False
            out.append(render_rows(store_rows))
        if args.json_out:
            all_rows = [*audit.rows, *store_rows]
            write_json(args.json_out, {'version': 1, 'date': today.isoformat(), 'notes': notes, 'rows': all_rows})
            out.append(f'Saved audit JSON to {args.json_out} (pass it as --previous next week).')
        out.append('\n## Friction lines (retire each: covered, mechanics, generic → the weekly skill PR, one-off)')
        out.extend(friction_lines(root, today))
        out.append('\n## Delete or archive?')
        if audit.cruft:
            out.append('Review this list in one reply. For files still in use, remove or update only the stale lines. Nothing here was deleted.')
            out.extend(f'- `{path}`: {"; ".join(reasons)}' for path, reasons in sorted(audit.cruft.items()))
        else:
            out.append('No candidates from completed checks; see Audit for any skipped checks.')
    print('\n'.join(out))
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     epilog='See references/morning.md and references/base-rules.md.')
    sub = parser.add_subparsers(dest='command', required=True)
    now = sub.add_parser('now', help='print the current UTC time; use it for every time you write')
    now.add_argument('--stamp', action='store_true', help='print `YYYY-MM-DD HH:MM UTC` instead of ISO 8601')
    watch = sub.add_parser('watch', help='watch all lanes and print rows when one changes')
    watch.add_argument('--by', required=True, help='only watch tasks started with this coordinator name')
    watch.add_argument('--max-hours', type=float, default=WATCH_DEFAULT_HOURS,
                       help=f'maximum watch duration (default: {WATCH_DEFAULT_HOURS})')

    def common(p, multi_root=False):
        if multi_root:
            p.add_argument('--root', type=pathlib.Path, action='append', required=True,
                           help='coordinator folder (repeat for several)')
        else:
            p.add_argument('--root', type=pathlib.Path, required=True, help='coordinator folder')
        p.add_argument('--fleet', type=pathlib.Path, help='fleet file (machines, disk floor, retired names/tools, pinned skill)')
        p.add_argument('--owner', help='owning coordinator (default: folder name with -local → -coord)')
        p.add_argument('--today', type=dt.date.fromisoformat, help='date to judge ages against (default: UTC today)')

    def audit_options(p):
        p.add_argument('--stale', action='append', metavar='WORD', help='extra retired name (repeatable)')
        p.add_argument('--state-words', type=int, help='STATE word budget (default: overlay or 1,600)')
        p.add_argument('--time-budget', type=float, metavar='SECONDS', default=AUDIT_SECONDS,
                       help=f'audit scan budget across all roots (default: {AUDIT_SECONDS}s; keeps partial rows)')
        p.add_argument('--prompt-days', type=int, default=PROMPT_DAYS,
                       help=f'check prompts changed within this many days (default: {PROMPT_DAYS})')
        p.add_argument('--lane-review-repo', metavar='OWNER/REPO', help='repo whose open "lane review" PRs to check')
        p.add_argument('--json-out', type=pathlib.Path, help='save the audit rows as JSON (the only write)')
        p.add_argument('--previous', type=pathlib.Path, help="last week's --json-out, to mark repeat rows")

    for name, text in (('morning', 'lane brief, morning.py sweep, disk, open asks'),
                       ('eod', 'morning.py --check --no-save, plus coordinator Git status'),
                       ('weekly', 'morning.py --check --no-save, plus audit and friction lines')):
        p = sub.add_parser(name, help=text)
        common(p)
        p.add_argument('--project', action='append', help='lane project for `lane brief` (repeatable)')
        if name == 'weekly':
            audit_options(p)
    audit = sub.add_parser('audit', help='drift check across coordinator folders; prints file:line rows')
    common(audit, multi_root=True)
    audit_options(audit)
    audit.add_argument('--json', action='store_true', help='print one JSON document')
    args = parser.parse_args(argv)
    if hasattr(args, 'prompt_days'):
        if not math.isfinite(args.time_budget) or args.time_budget <= 0:
            parser.error('--time-budget must be a finite positive number')
        if args.prompt_days < 0:
            parser.error('--prompt-days must not be negative')
        try:
            (args.today or utc_now().date()) - dt.timedelta(days=args.prompt_days)
        except (OverflowError, ValueError):
            parser.error('--prompt-days is too large')

    if args.command == 'now':
        moment = utc_now()
        print(moment.strftime('%Y-%m-%d %H:%M UTC') if args.stamp else moment.isoformat().replace('+00:00', 'Z'))
        return 0
    if args.command == 'watch':
        if not math.isfinite(args.max_hours * 3600) or args.max_hours <= 0:
            parser.error('--max-hours must be a finite positive number')
        return run_watch(args)
    if args.command in ('morning', 'eod', 'weekly'):
        return routine(args, args.command)
    roots = [root.expanduser() for root in args.root]
    missing = [str(root) for root in roots if not root.is_dir()]
    if missing:
        parser.error('not a folder: ' + ', '.join(missing))
    if args.owner and len(roots) > 1:
        parser.error('--owner needs exactly one --root')
    today = args.today or utc_now().date()
    result, notes = run_audit(roots, args, today)
    document = {'version': 1, 'date': today.isoformat(), 'notes': notes, 'rows': result.rows}
    if args.json_out:
        write_json(args.json_out, document)
    if args.json:
        print(json.dumps(document, indent=2))
    else:
        print('\n'.join([*notes, render_rows(result.rows)]))
    return 1 if result.rows or result.timed_out else 0


if __name__ == '__main__':
    sys.exit(main())
