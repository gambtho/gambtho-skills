#!/usr/bin/env python3
"""Coordinator routines: morning, eod, weekly, audit, retirement-audit, watch and now.

morning/eod/weekly wrap `lane brief --json` and the shared morning.py checker for one
coordinator folder; audit is the drift check across one or more folders. This script
writes nothing itself except an explicitly requested --json-out file. The wrapped
morning.py writes what references/morning.md says: `morning` runs its sweep (advances
`.morning-last-run`); `eod` and `weekly` run `--check --no-save` (writes STATE-DRIFT
receipts, never the sweep stamp).

Exit codes for morning, eod, weekly and audit: 0 = required reads worked and no
routine findings; 1 = reads worked with findings; 2 = a required read failed
(result unknown, even if there are findings), --json-out could not be written,
or a usage error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import fnmatch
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
from enum import IntEnum
from typing import Literal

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
SIMILAR = 0.85
MIN_WORDS = 8
FRICTION_DAYS = 14
LANE_REVIEW_DAYS = 7
PROMPT_DAYS = 7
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
INCOMPLETE = re.compile(r'^(?:#+ Failed queries\b|Activity unknown(?:\.$|:)|Activity coverage unknown\b|'
                        r'- Failed queries: [1-9])', re.M)
LEGACY_ARCHIVE_TEXT = r'CLOSED-(?:\*|<month>|YYYY-MM|\d{4}-\d{2})\.md'
ARCHIVE_VERBS = r'append|archive|copy|create|fold|migrate|move|put|save|store|write'
LEGACY_ARCHIVE_WRITE = re.compile(
    rf'\b(?:{ARCHIVE_VERBS})\b(?:[^.;\n]{{0,120}}?\b(?:to|into|in)\s+|\s+)[`"]?'
    rf'({LEGACY_ARCHIVE_TEXT})', re.I)
ARCHIVE_READ_ONLY = re.compile(
    rf'\b(?:read[- ]only|legacy history|migration input|never (?:{ARCHIVE_VERBS})|'
    rf'do not (?:{ARCHIVE_VERBS}))\b', re.I)


class Outcome(IntEnum):
    """Worst result wins when a routine combines observations."""

    CLEAN = 0
    FINDINGS = 1
    UNKNOWN = 2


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


def read(path: pathlib.Path) -> str | None:
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None


def optional_file(path: pathlib.Path) -> bool:
    """Only an absent entry is optional; broken links and non-files fail the read."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    if not path.is_file():
        raise OSError(f'not a readable file: {path.name}')
    return True


def optional_json_object(path: pathlib.Path) -> dict:
    if not optional_file(path):
        return {}
    document = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(document, dict):
        raise ValueError(f'{path.name} is not a JSON object')
    return document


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


def deadline_date(year: str | None, month: str, day: str, today: dt.date) -> dt.date | None:
    if year is not None:
        return year_date(year, month, day, today)
    try:
        # A leap year validates every possible month/day pair.
        annual = dt.date(2000, int(month), int(day))
    except ValueError:
        return None
    cutoff = dt.date.fromordinal(max(1, today.toordinal() - 30))
    for candidate_year in range(cutoff.year, dt.MAXYEAR + 1):
        try:
            candidate = annual.replace(year=candidate_year)
        except ValueError:  # February 29 in a non-leap year
            continue
        if candidate >= cutoff:
            return candidate
    return None


# ---------------------------------------------------------------- fleet file

def fleet_info(path: pathlib.Path | None) -> dict:
    info = {'path': str(path) if path else None, 'retired': [], 'floor_gib': None, 'filesystem': None,
            'floor_error': None, 'writer': None, 'text': None, 'error': None}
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
        info['retired'] += [name for name in names if not name.startswith('<')]
    floor_lines = re.findall(r'^[ \t]*(?:[-*][ \t]+)?(Disk floor\b.*)$', text, re.M)
    if floor_lines:
        floor = re.fullmatch(r'Disk floor:[ \t]*(\d+(?:\.\d+)?)[ \t]+GiB(?:[ \t]+free)?'
                             r'(?:[ \t]+on[ \t]+(?:`([^`]+)`|([^`\s]+)))?',
                             floor_lines[0].rstrip().removesuffix('.'))
        filesystem = (floor[2] or floor[3]) if floor else None
        if (len(floor_lines) == 1 and floor and 0 < float(floor[1]) < float('inf')
                and (filesystem is None or filesystem.startswith(('/', '~/')))):
            info['floor_gib'] = float(floor[1])
            info['filesystem'] = filesystem
        else:
            info['floor_error'] = 'unsupported disk floor; use `Disk floor: <N> GiB` with an optional local filesystem path'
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


def copied(text: str, base: list[tuple[str, str, set]]) -> list[tuple[int, str]]:
    hits = []
    for offset, sentence in sentences(text):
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


def prompt_dates(root: pathlib.Path, paths: list[pathlib.Path], today: dt.date) -> dict[pathlib.Path, dt.date]:
    """Index the last change on the checked-out line of history in one Git walk."""
    if not paths:
        return {}
    env = {**git_environment(), 'GIT_NO_LAZY_FETCH': '1', 'LC_ALL': 'C'}

    def git(*args):
        return subprocess.run(['git', '-C', str(root), *args], capture_output=True, timeout=TIMEOUT,
                              stdin=subprocess.DEVNULL, env=env, check=False)

    try:
        repository = git('rev-parse', '--is-inside-work-tree')
    except FileNotFoundError:
        if os.path.lexists(root / '.git'):
            raise
        return {path: filesystem_date(path) for path in paths}
    if repository.returncode != 0 and (os.path.lexists(root / '.git') or not repository.stderr.startswith(
            b'fatal: not a git repository (or any of the parent directories)')):
        raise OSError('could not determine whether the coordinator folder is in a Git worktree')
    if repository.stdout.strip() != b'true':
        return {path: filesystem_date(path) for path in paths}

    dates = dict.fromkeys(paths, today)
    pending = {os.fsencode(path.relative_to(root)): path for path in paths}
    history = git('log', '--first-parent', '--diff-merges=first-parent', '--relative',
                  '--no-renames', '--no-show-signature', '--no-notes', '--format=%x00%ct',
                  '--name-only', '-z', '--', 'lanes/')
    if history.returncode != 0:
        raise OSError('could not read prompt Git history')
    # Empty field starts a commit header; Git prefixes its first filename with a newline.
    fields = iter(history.stdout.split(b'\0'))
    date = today
    for field in fields:
        if not field:
            timestamp = next(fields, b'')
            if not timestamp:
                break
            date = dt.datetime.fromtimestamp(int(timestamp), dt.timezone.utc).date()
            field = next(fields, b'').removeprefix(b'\n')
        path = pending.pop(field, None)
        if path is not None:
            dates[path] = date
            if not pending:
                break
    return dates


def is_placeholder(value: str) -> bool:
    return bool(re.search(r'<[^>]+>', value))


def config_value(root: pathlib.Path, pattern: str) -> str | None:
    text = read(root / 'COORDINATION.md') or ''
    match = re.search(pattern, text, re.M)
    return match[1].strip() if match else None


def lane_prefix(config: dict, markdown: str) -> str | None:
    value = config.get('lane_prefix') or load_morning().markdown_lane_prefix(markdown)
    return value if isinstance(value, str) and not value.startswith('<') else None


def state_budget(root: pathlib.Path, default: int, override: int | None) -> int:
    if override is not None:
        return override
    value = config_value(root, r'STATE budget:\s*([\d,]+)\s*words')
    return min(default, int(value.replace(',', ''))) if value else default


class Audit:
    def __init__(self, today: dt.date, fleet: dict, stale: list[str], state_words: int | None,
                 prompt_days: int):
        self.today, self.fleet, self.state_words, self.prompt_days = today, fleet, state_words, prompt_days
        self.stale = sorted(set([*fleet['retired'], *stale]))
        self.default_state_words = load_morning().WORD_BUDGETS['STATE']
        self.rows: list[dict] = []
        self.incomplete = False
        self.base: list[tuple[str, str, set]] = []
        for name in ('base-rules.md', 'lane-rules.md'):
            text = read(REFS / name)
            if text is None:
                self.add(name, 1, 'read', 'skill package', f'unreadable bundled {name}', incomplete=True)
                continue
            text = text.split('\n## Effort file', 1)[0]
            self.base.extend((name, sentence, set(sentence.split())) for _, sentence in sentences(text))

    @property
    def outcome(self) -> Outcome:
        if self.incomplete:
            return Outcome.UNKNOWN
        return Outcome.FINDINGS if self.rows else Outcome.CLEAN

    def add(self, where: str, line: int | str, check: str, owner: str, detail: str, key: str = '', *,
            incomplete: bool = False):
        self.incomplete |= incomplete
        digest = hashlib.sha256(f'{check}|{where}|{key or detail}'.encode()).hexdigest()[:12]
        self.rows.append({'id': digest, 'file': where, 'line': line, 'check': check, 'owner': owner,
                          'detail': detail, 'repeat': False})

    def list_paths(self, directory: pathlib.Path, pattern: str, where: str, owner: str, *,
                   optional: bool = False) -> list[pathlib.Path]:
        try:
            if optional:
                try:
                    directory.lstat()
                except FileNotFoundError:
                    return []
            return sorted(path for path in directory.iterdir() if fnmatch.fnmatchcase(path.name, pattern))
        except OSError:
            self.add(where, 1, 'read', owner, f'could not list {pattern}', incomplete=True)
            return []

    def run_root(self, root: pathlib.Path, owner: str):
        label = root.name
        rel = lambda path: f'{label}/{path.relative_to(root).as_posix()}'
        project = owner[:-len('-coord')] if owner.endswith('-coord') else owner
        overlay = {}
        for name in (*OVERLAY_FILES, 'PEOPLE.md'):
            path = root / name
            try:
                if optional_file(path):
                    overlay[name] = path.read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                overlay[name] = None
                self.add(rel(path), 1, 'read', owner, f'unreadable {name}', incomplete=True)
        people = overlay.pop('PEOPLE.md', None)
        state_path = root / 'STATE.md'
        state = read(state_path)
        # Pointers, not copies.
        if 'AGENTS.md' not in overlay:
            self.add(f'{label}/AGENTS.md', 1, 'pointer', owner, 'missing AGENTS.md (the project overlay)')
        pointer_text = ' '.join(text or '' for text in overlay.values())
        for name in ('base-rules.md', 'lane-rules.md'):
            if name not in pointer_text:
                self.add(f'{label}/AGENTS.md', 1, 'pointer', owner, f'no pointer to the skill\'s {name}', key=name)
        for name, text in overlay.items():
            hits = copied(text or '', self.base)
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
        if people is not None:
            scanned['PEOPLE.md'] = people
        for name, text in scanned.items():
            for number, line in enumerate((text or '').splitlines(), 1):
                if HISTORY.search(line):
                    continue
                for term in self.stale:
                    if re.search(rf'(?<![\w-]){re.escape(term)}(?![\w-])', line):
                        self.add(f'{label}/{name}', number, 'stale-fact', owner,
                                 f'names retired `{term}` as current', key=f'{term}:{line.strip()}')
        # Read all current and legacy archive history. A missing archive is valid.
        archive_paths = []
        canonical = root / 'STATE-archive.md'
        if canonical.exists() or canonical.is_symlink():
            archive_paths.append(canonical)
        legacy = self.list_paths(root, 'CLOSED-*.md', label, owner)
        if len(legacy) > 100:
            self.add(rel(root), 1, 'archive', owner, 'archive coverage truncated: more than 100 CLOSED-*.md files',
                     incomplete=True)
            legacy = legacy[:100]
        archive_paths.extend(legacy)
        for path in archive_paths:
            if not path.is_file() or read(path) is None:
                self.add(rel(path), 1, 'archive', owner, f'unreadable archive history: {path.name}', incomplete=True)

        # Never direct new writes to monthly CLOSED files; legacy history stays read-only.
        archive_sources = dict(scanned)
        prompt_sources = {}
        config_path = root / 'coordination.json'
        try:
            config = optional_json_object(config_path)
        except (OSError, ValueError):
            self.add(rel(config_path), 1, 'read', owner, 'unreadable or invalid coordination.json', incomplete=True)
            config = {}
        prefix = lane_prefix(config, overlay.get('COORDINATION.md') or '')
        input_prefix = f'{prefix or "W"}-input-'.lower()
        prompts = root / 'lanes'
        for path in self.list_paths(prompts, '*.md', rel(prompts), owner, optional=True):
            if PROMPT_NAME.match(path.name) and not re.search(r'RULES|TEMPLATE|OVERLAY', path.name, re.I):
                text = read(path) if path.is_file() else None
                if text is None:
                    self.add(rel(path), 1, 'prompt-shape', owner, 'unreadable prompt', incomplete=True)
                    continue
                archive_sources[path.relative_to(root).as_posix()] = text
                if not path.name.lower().startswith(input_prefix):
                    prompt_sources[path] = text
        for name, text in archive_sources.items():
            for number, line in enumerate((text or '').splitlines(), 1):
                archive_write = LEGACY_ARCHIVE_WRITE.search(line)
                clause_start = max(line.rfind(';', 0, archive_write.start()),
                                   line.rfind('.', 0, archive_write.start())) + 1 \
                    if archive_write else 0
                clause_end = min((position for position in (
                    line.find(';', archive_write.end()),
                    line.find('.', archive_write.end())) if position >= 0),
                    default=len(line)) if archive_write else 0
                clause = line[clause_start:clause_end]
                if archive_write and not ARCHIVE_READ_ONLY.search(clause):
                    self.add(f'{label}/{name}', number, 'archive-write', owner,
                             f'directs a new write to {archive_write[1]}; '
                             'new entries belong in STATE-archive.md', key=line.strip())

        # Shape: STATE, prompts, launch lines.
        if state is None:
            self.add(rel(state_path), 1, 'state-shape', owner, 'missing or unreadable STATE.md', incomplete=True)
        else:
            headings = [line for line in state.splitlines() if re.match(r'^#{1,3}\s', line) or line.startswith('**Goal')]
            missing = [name for name in STATE_SECTIONS
                       if not any(name.lower() in heading.lower() for heading in headings)]
            if PLANS_HEADINGS.isdisjoint(heading.rstrip() for heading in headings):
                missing.append('Plans in flight')
            if missing:
                self.add(rel(state_path), 1, 'state-shape', owner, 'missing sections: ' + ', '.join(missing),
                         key=','.join(missing))
            budget = state_budget(root, self.default_state_words, self.state_words)
            words = len(state.split())
            if words > budget:
                self.add(rel(state_path), 1, 'state-budget', owner, f'{words}/{budget} words', key='budget')
        cutoff = self.today - dt.timedelta(days=self.prompt_days)
        try:
            dates = prompt_dates(root, list(prompt_sources), self.today)
        except (OSError, subprocess.TimeoutExpired, ValueError, OverflowError):
            self.add(rel(prompts), 1, 'read', owner, 'could not determine prompt change dates', incomplete=True)
            dates = {}
        for path, date in dates.items():
            if date < cutoff:
                continue
            lines = prompt_sources[path].splitlines()
            found = [next((n for n, line in enumerate(lines, 1) if line.strip() == heading), None)
                     for heading in PROMPT_HEADINGS]
            absent = [heading for heading, number in zip(PROMPT_HEADINGS, found) if number is None]
            present = [number for number in found if number is not None]
            if absent:
                self.add(rel(path), 1, 'prompt-shape', owner, 'missing ' + ', '.join(f'`{h}`' for h in absent))
            elif present != sorted(present):
                self.add(rel(path), present[0], 'prompt-shape', owner, 'the four headings are out of order')
        for name in ('STATE.md', 'COORDINATION.md', 'AGENTS.md'):
            text = scanned.get(name)
            for number, line in enumerate((text or '').splitlines(), 1):
                if not LAUNCH.search(line) or HISTORY.search(line):
                    continue
                problems = []
                if '--creation-id' not in line:
                    problems.append('no `--creation-id`')
                label_value = re.search(r'--label[\s=]+"?([^"\s`]+)', line)
                pattern = rf'{re.escape(prefix)}\d+' if prefix else r'[A-Za-z][A-Za-z-]*\d+'
                if not label_value:
                    problems.append('no `--label`')
                elif not is_placeholder(label_value[1]) and not re.fullmatch(pattern, label_value[1]):
                    problems.append(f'`--label {label_value[1]}` is not <prefix><n>' + (f' ({prefix}<n>)' if prefix else ''))
                by = re.search(r'--by[\s=]+"?([^"\s`]+)', line)
                if not by:
                    problems.append('no `--by`')
                elif not is_placeholder(by[1]) and by[1] != f'{project}-coord':
                    problems.append(f'`--by {by[1]}` is not `{project}-coord`')
                if problems:
                    self.add(f'{label}/{name}', number, 'launch-line', owner, '; '.join(problems),
                             key=normalize(line))
        # Loop health.
        friction_path = root / 'reports' / 'SKILL-FRICTION.md'
        try:
            friction = friction_path.read_text(encoding='utf-8') if optional_file(friction_path) else None
        except (OSError, UnicodeError):
            self.add(rel(friction_path), 1, 'read', owner, 'unreadable friction file', incomplete=True)
            friction = None
        if friction is not None:
            bad, retired_section = [], False
            for number, line in enumerate(friction.splitlines(), 1):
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

    def temp_rules(self, files: dict, label: str, owner: str):
        for name, text in files.items():
            for number, line in enumerate((text or '').splitlines(), 1):
                for match in UNTIL.finditer(line):
                    date = deadline_date(match[1], match[2], match[3], self.today)
                    if date and date < self.today:
                        self.add(f'{label}/{name}', number, 'temp-rule', owner,
                                 f'temporary rule "{match[0]}" has passed ({date.isoformat()})', key=line.strip())

    def run_fleet(self):
        if self.fleet['error']:
            self.add(self.fleet['path'], 1, 'fleet', self.fleet['writer'] or 'fleet writer', self.fleet['error'],
                     incomplete=True)
        elif self.fleet['text'] is not None:
            self.temp_rules({pathlib.Path(self.fleet['path']).name: self.fleet['text']}, 'fleet',
                            self.fleet['writer'] or 'fleet writer')

    def lane_review(self, repo: str, owner: str):
        try:
            result = subprocess.run(['gh', 'pr', 'list', '-R', repo, '--state', 'open', '--search', 'lane review in:title',
                                     '--limit', str(REVIEW_PR_LIMIT), '--json', 'number,title,createdAt,url'], capture_output=True, text=True,
                                    timeout=TIMEOUT, stdin=subprocess.DEVNULL, check=False)
            prs = json.loads(result.stdout) if result.returncode == 0 else None
        except (OSError, UnicodeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            prs = None
        if not isinstance(prs, list):
            self.add(repo, '-', 'lane-review', owner, 'unknown: could not list open PRs', incomplete=True)
            return
        if len(prs) >= REVIEW_PR_LIMIT:
            self.add(repo, '-', 'lane-review', owner,
                     f'unknown: {REVIEW_PR_LIMIT}+ matching open PRs; coverage incomplete', incomplete=True)
        malformed = False
        for pr in prs:
            try:
                if not re.search(r'lane review', pr['title'], re.I):
                    continue
                opened = dt.datetime.fromisoformat(pr['createdAt'].replace('Z', '+00:00')).date()
                url, number = pr['url'], pr['number']
                if not isinstance(url, str) or type(number) is not int:
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError):
                malformed = True
                continue
            age = (self.today - opened).days
            if age > LANE_REVIEW_DAYS:
                self.add(url, '-', 'lane-review', owner, f'open {age} days; read it, then merge or close it',
                         key=str(number))
        if malformed:
            self.add(repo, '-', 'lane-review', owner, 'unknown: invalid PR data', incomplete=True)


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
    notes = []
    fleet = fleet_info(args.fleet)
    audit = Audit(today, fleet, args.stale or [], args.state_words, args.prompt_days)
    audit.run_fleet()
    for root in roots:
        owner = args.owner if args.owner and len(roots) == 1 else owner_for(root)
        audit.run_root(root, owner)
    if args.lane_review_repo:
        audit.lane_review(args.lane_review_repo, args.owner or owner_for(roots[0]))
    note = mark_repeats(audit.rows, args.previous)
    if note:
        notes.append(note)
        audit.incomplete = True
    if not fleet['path']:
        notes.append('no --fleet given: retired names limited to --stale')
    return audit, notes


def write_json(path: pathlib.Path, document: dict) -> bool:
    try:
        path.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    except OSError as error:
        print(f'error: could not write audit JSON: {error}', file=sys.stderr)
        return False
    return True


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
    """Print changed lane rows and exit on the next actionable status change."""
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
        grace = WATCH_SUBPROCESS_GRACE_SECONDS if first else WATCH_RETRY_SECONDS
        timeout = 0 if first else min(WATCH_TIMEOUT, max(1, int(left)))
        command = ['lane', 'wait', '--all', '--by', args.by,
                   '--timeout', str(timeout), '--json']
        if cursor:
            command[5:5] = ['--cursor', cursor]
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
        if lines:
            try:
                for line in lines:
                    print(line, file=stdout)
                stdout.flush()
            except (BrokenPipeError, OSError):
                return 1
        if not save_watch_cursor(cursor_path, next_cursor, stderr):
            return 1
        if lines:
            return 0
        cursor, first, recovering_cursor = next_cursor, False, False


# ---------------------------------------------------------------- routines

def lane_brief(project: str) -> tuple[str, bool]:
    try:
        result = subprocess.run(['lane', 'brief', project, '--json'], capture_output=True, text=True,
                                timeout=TIMEOUT * 2, stdin=subprocess.DEVNULL, check=False)
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
        return f'- {project}: unknown (lane brief failed: {error.__class__.__name__})', False
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        lines = (result.stderr.strip() or result.stdout.strip()).splitlines()
        detail = (lines or ['no output'])[0][:200]
        why = f'exited {result.returncode}: {detail}' if result.returncode else 'returned invalid JSON'
        return f'- {project}: unknown (lane brief {why})', False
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


def run_checker(root: pathlib.Path, mode: str, state_words: int | None = None) -> tuple[str, bool]:
    try:
        configured = optional_file(root / 'coordination.json')
    except OSError:
        return 'unknown: cannot read coordination.json', False
    if not configured:
        return 'not checked: no coordination.json in this folder (see references/morning.md)', True
    command = [sys.executable, str(HERE / 'morning.py'), '--root', str(root)]
    if mode != 'morning':
        command += ['--check', '--no-save']
        if state_words is not None:
            command += ['--state-words', str(state_words)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=330,
                                stdin=subprocess.DEVNULL, check=False)
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
        return f'unknown: morning.py did not finish ({error.__class__.__name__})', False
    output = result.stdout.strip() or '(no output)'
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        diagnostic = next((line for line in lines if line.startswith('morning.py: error:')),
                          lines[0] if lines else 'no stderr')
        return f'unknown: morning.py exited {result.returncode} {diagnostic[:200]}\n{output}', False
    if INCOMPLETE.search(output):
        return f'unknown: some reads failed (see Failed queries)\n{output}', False
    return output, True


def disk_line(root: pathlib.Path, fleet: dict) -> tuple[str, Outcome]:
    if fleet['error'] or fleet['floor_error']:
        return fleet['error'] or f'unknown: {fleet["floor_error"]}', Outcome.UNKNOWN
    target = pathlib.Path(fleet['filesystem']) if fleet['filesystem'] else root
    try:
        target = target.expanduser()
        free = shutil.disk_usage(target).free / 2**30
    except (OSError, RuntimeError) as error:
        return f'unknown: cannot read free space on {target} ({error.__class__.__name__})', Outcome.UNKNOWN
    if fleet['floor_gib'] is None:
        return (f'{free:.0f} GiB free on {target}; no floor (no fleet file or no `Disk floor:` line), so not called healthy',
                Outcome.CLEAN)
    below = free < fleet['floor_gib']
    flag = ' — below the floor: **Needs the human**' if below else ''
    return (f'{free:.0f} GiB free on {target}; floor {fleet["floor_gib"]:.0f} GiB (fleet file){flag}',
            Outcome.FINDINGS if below else Outcome.CLEAN)


def table_value(value: str) -> str | None:
    text = re.sub(r'\[([^]]+)\]\([^)]*\)', r'\1', value).strip().strip('`*_')
    if not text or re.search(r'^(?:none|n/?a|unset|<[^>]+>)$', text, re.I):
        return None
    return text


def coordination_repos(root: pathlib.Path) -> tuple[
    dict[str, pathlib.Path | Literal['none'] | None], list[tuple[str, int, str]]
]:
    """Resolve explicit paths, opt-outs and default stores from the project config."""
    repos: dict[str, pathlib.Path | Literal['none'] | None] = {}
    morning = load_morning()
    entries, table_notes = morning.coordination_repository_table(read(root / 'COORDINATION.md') or '')
    notes = [('COORDINATION.md', number, note) for number, note in table_notes]
    for repo, _, values in entries:
        profile_cell = values.get('review profile', '')
        if profile_cell.strip('`*_').lower() == 'none':
            repos[repo] = 'none'
        elif profile := table_value(profile_cell):
            path = pathlib.Path(profile).expanduser()
            repos[repo] = path if path.is_absolute() else root / path
        else:
            repos[repo] = None

    try:
        config = morning.read_project_config(root)
    except FileNotFoundError:
        return repos, notes
    except (OSError, ValueError) as error:
        notes.append(('coordination.json', 1, f'coordination.json is unreadable: {error}'))
        return repos, notes
    opted_out = {repo.lower() for repo, store in repos.items() if store == 'none'}
    for repo in config['repos']:
        if morning.valid_github_repo(repo) and repo.lower() not in opted_out:
            repos.setdefault(repo, None)
    return repos, notes


def aliased_review_repo(repo: str, store_root: pathlib.Path) -> tuple[str, str | None]:
    try:
        aliases = optional_json_object(store_root / 'aliases.json')
    except (OSError, ValueError):
        return repo, 'aliases.json is unreadable or invalid'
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
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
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
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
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
    repos, notes = coordination_repos(root)
    owner = owner_for(root)
    lines = [f'- {file}:{number}: {note}' for file, number, note in notes]
    # Table diagnostics are advisory; unreadable JSON still makes the check unknown.
    rows = [review_store_row(owner, 'review-store-unknown', note, note, file)
            for file, _, note in notes if file == 'coordination.json']
    if not repos:
        return ['not checked: no repositories in COORDINATION.md or coordination.json', *lines], rows
    cutoff = today - dt.timedelta(days=STORE_DAYS)
    for repo, configured in sorted(repos.items()):
        if configured == 'none':
            lines.append(f'- `{repo}`: skipped (Review profile: none)')
            continue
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
    return lines, rows


def open_asks(root: pathlib.Path) -> tuple[list[dict], str | None]:
    state = read(root / 'STATE.md')
    if state is None:
        return [], 'unknown: no STATE.md'
    morning, asks = load_morning(), load_asks()
    if (root / 'coordination.json').exists():
        try:
            morning.configure(root.resolve())
        except (OSError, ValueError) as error:
            return [], f'unknown: cannot load project configuration: {error}'
    text = '\n'.join(line for _, line in section(state, 'Needs the human'))
    # An item that mentions a lane ID asks about the matching row's PRs.
    rows = {re.sub(r'[`*\[\]]', '', line.split('|')[1]).strip(): line
            for _, line in section(state, 'Open lanes') if line.startswith('|') and line.count('|') > 2}
    text += ''.join('\n' + rows[lane] for lane in dict.fromkeys(re.findall(r'\b([A-Za-z][A-Za-z-]*\d+)\b', text))
                    if lane in rows)
    results, seen = [], set()
    for ref in morning.parse_pr_refs(text, include_bare=True):
        repo, number, alias = ref['repo'], ref['number'], ref['alias']
        key = (repo or alias, number)
        if key in seen:
            continue
        seen.add(key)
        if repo:
            results.append(asks.check(repo, number))
        else:
            detail = f'unresolved repository alias {alias}' if alias else 'no single default repository'
            results.append({'ref': f'{alias}#{number}', 'verdict': "DON'T ASK", 'reason': f'unknown: {detail}'})
    return results, None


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
    root = args.root.expanduser()
    if not root.is_dir():
        print(f'error: {root} is not a folder', file=sys.stderr)
        return Outcome.UNKNOWN
    root = root.resolve()
    today = args.today or utc_now().date()
    fleet = fleet_info(args.fleet)
    outcome = Outcome.CLEAN
    out = [f'# {mode} for {root.name}', f'Observed: {utc_now().isoformat().replace("+00:00", "Z")}']
    def progress(stage):
        if mode == 'weekly':
            print(f'weekly: {stage}', file=sys.stderr, flush=True)

    progress('lane brief')
    out.append('\n## Lane brief')
    if not args.project:
        out.append('not checked: no --project given')
    for project in args.project or []:
        line, confirmed = lane_brief(project)
        out.append(line)
        if not confirmed:
            outcome = Outcome.UNKNOWN
    out.append('\n## Shared checker (morning.py ' + ('sweep' if mode == 'morning' else '--check --no-save') + ')')
    progress('shared checker')
    text, confirmed = run_checker(root, mode, getattr(args, 'state_words', None))
    out.append(text)
    if not confirmed:
        outcome = Outcome.UNKNOWN
    if mode == 'eod':
        out.append('\n## Coordinator Git')
        line, confirmed = coordinator_git_line(root)
        out.append(line)
        if not confirmed:
            outcome = Outcome.UNKNOWN
    out.append('\n## Disk')
    progress('disk')
    line, disk_outcome = disk_line(root, fleet)
    out.append(line)
    outcome = max(outcome, disk_outcome)
    out.append('\n## Open asks in STATE (re-checked live)')
    progress('open asks')
    rows, note = open_asks(root)
    if note:
        out.append(note)
        outcome = Outcome.UNKNOWN
    elif not rows:
        out.append('none found in "Needs the human"')
    else:
        out.extend(load_asks().render(row) for row in rows)
        if any(row['reason'].startswith('unknown') for row in rows):
            outcome = Outcome.UNKNOWN
    if mode == 'weekly':
        progress('coordination audit')
        audit, notes = run_audit([root], args, today)
        outcome = max(outcome, audit.outcome)
        progress('private review store')
        store_lines, store_rows = private_review_store_check(root, today)
        store_repeat_note = mark_repeats(store_rows, args.previous)
        out.append('\n## Audit')
        out.extend(notes)
        out.append(render_rows(audit.rows))
        out.append('\n## Private review store')
        if store_repeat_note:
            out.append(store_repeat_note)
            outcome = Outcome.UNKNOWN
        out.extend(store_lines)
        if store_rows:
            store_outcome = (Outcome.UNKNOWN if any(row['check'] == 'review-store-unknown' for row in store_rows)
                             else Outcome.FINDINGS)
            outcome = max(outcome, store_outcome)
            out.append(render_rows(store_rows))
        if args.json_out:
            all_rows = [*audit.rows, *store_rows]
            if write_json(args.json_out, {'version': 1, 'date': today.isoformat(), 'rows': all_rows}):
                out.append(f'Saved audit JSON to {args.json_out} (pass it as --previous next week).')
            else:
                outcome = Outcome.UNKNOWN
        out.append('\n## Friction lines (use the weekly disposition check before retiring)')
        progress('friction lines')
        out.extend(friction_lines(root, today))
    print('\n'.join(out))
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     epilog='See references/morning.md and references/base-rules.md.')
    sub = parser.add_subparsers(dest='command', required=True)
    now = sub.add_parser('now', help='print the current UTC time; use it for every time you write')
    now.add_argument('--stamp', action='store_true', help='print `YYYY-MM-DD HH:MM UTC` instead of ISO 8601')
    watch = sub.add_parser('watch', help='watch all lanes and exit after an actionable change')
    watch.add_argument('--by', required=True, help='only watch tasks started with this coordinator name')
    watch.add_argument('--max-hours', type=float, default=WATCH_DEFAULT_HOURS,
                       help=f'maximum watch duration (default: {WATCH_DEFAULT_HOURS})')

    def common(p, multi_root=False):
        if multi_root:
            p.add_argument('--root', type=pathlib.Path, action='append', required=True,
                           help='coordinator folder (repeat for several)')
        else:
            p.add_argument('--root', type=pathlib.Path, required=True, help='coordinator folder')
        p.add_argument('--fleet', type=pathlib.Path, help='fleet file (machines, disk floor, retired names)')
        p.add_argument('--owner', help='owning coordinator (default: folder name with -local → -coord)')
        p.add_argument('--today', type=dt.date.fromisoformat, help='date to judge ages against (default: UTC today)')

    def audit_options(p):
        p.add_argument('--stale', action='append', metavar='WORD', help='extra retired name (repeatable)')
        p.add_argument('--state-words', type=int, help='STATE word budget (default: overlay or 1,600)')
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
    retirement = sub.add_parser('retirement-audit', help='read-only retirement inventory; never applies cleanup')
    retirement.add_argument('--root', type=pathlib.Path, required=True, help='coordinator folder')
    retirement.add_argument('--today', type=dt.date.fromisoformat, help='UTC date for age checks')
    retirement.add_argument('--repo-idle-days', type=int, default=30,
                            help='days without lane PR activity for a repository to be inactive (default: %(default)s)')
    retirement.add_argument('--lane-prefix', help='override coordination.json or COORDINATION.md (fallback: W)')
    retirement.add_argument('--topic', nargs=3, metavar=('SLUG', 'LAST-WORK-DATE', 'SOURCE'),
                            action='append', default=[], help='inspect a topic with dated evidence (repeatable)')
    retirement.add_argument('--pin', nargs=2, metavar=('KEY', 'SOURCE'), action='append', default=[],
                            help='protect a topic, lane, report group or path with an indirect reference (repeatable)')
    retirement.add_argument('--references-reviewed', action='store_true',
                            help='nominate only after reviewing live and indirect references; see base-rules.md')
    audit = sub.add_parser('audit', help='drift check across coordinator folders; prints file:line rows')
    common(audit, multi_root=True)
    audit_options(audit)
    audit.add_argument('--json', action='store_true', help='print one JSON document')
    args = parser.parse_args(argv)
    if getattr(args, 'state_words', None) is not None and args.state_words < 1:
        parser.error('--state-words must be positive')
    if hasattr(args, 'prompt_days'):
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
    if args.command == 'retirement-audit':
        if args.repo_idle_days <= 0:
            parser.error('--repo-idle-days must be positive')
        sys.dont_write_bytecode = True
        import retirement

        return retirement.audit(args, args.today or utc_now().date(), lane_prefix)
    if args.command in ('morning', 'eod', 'weekly'):
        return routine(args, args.command)
    roots = [root.expanduser() for root in args.root]
    missing = [str(root) for root in roots if not root.is_dir()]
    if missing:
        parser.error('not a folder: ' + ', '.join(missing))
    if args.owner and len(roots) > 1:
        parser.error('--owner needs exactly one --root')
    today = args.today or utc_now().date()
    result, notes = run_audit([root.resolve() for root in roots], args, today)
    document = {'version': 1, 'date': today.isoformat(), 'notes': notes, 'rows': result.rows}
    outcome = result.outcome
    if args.json_out and not write_json(args.json_out, document):
        outcome = Outcome.UNKNOWN
    if args.json:
        print(json.dumps(document, indent=2))
    else:
        print('\n'.join([*notes, render_rows(result.rows)]))
    return outcome


if __name__ == '__main__':
    sys.exit(main())
