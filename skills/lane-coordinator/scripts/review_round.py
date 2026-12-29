#!/usr/bin/env python3
"""Prepare private review drafts, collect finished reports and seed a summary."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

REFERENCE = Path(__file__).resolve().parent.parent / 'references' / 'review-round.md'
PRIMARY = ('issues', 'cohort-path', 'feature-inventory', 'simplicity', 'area-deep-dive', 'owner-trips')
PORTIONS = (*PRIMARY, 'verify')
DEFAULT = ('issues', 'cohort-path', 'simplicity', 'area-deep-dive', 'verify')
SPLIT = ('issues-2', 'cohort-path-2', 'area-deep-dive-2')
SKELETONS = {
    'CONTEXT-base.md': '# Stable context\n\n<!-- Describe the product, owner goal, users, next cohort and success bar.\n'
                       'List platforms, key journeys, latest walk sources and decisions in force. -->\n',
    'LEDGER.md': '# Review decisions\n\n<!-- One line per decision:\n'
                 '- YYYY-MM-DD | item | accepted / declined / deferred until DATE | issue or PR\n-->\n',
    'portions.md': '# Review scope\n\n<!-- Uncomment by moving these bullets below the comment.\n'
                   '- Checkout: <product checkout path (absolute or relative to the project folder)>\n'
                   '- GitHub: <owner/repo (optional)>\n'
                   '- Source: src/**/*.py\n'
                   '- Area: <area name> | src/<area>/** tests/<area>/**\n-->\n',
}


def read(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def write_new(path: Path, text: str) -> None:
    with path.open('x', encoding='utf-8') as stream:
        stream.write(text)


def templates() -> dict[str, str]:
    return dict(re.findall(r'^### ([\w-]+)\n\n```markdown\n(.*?)^```$', read(REFERENCE), re.M | re.S))


def render(template: str, values: dict[str, str]) -> str:
    # Substitute template tokens once; inserted text is data, not another template.
    return re.sub(r'\{([A-Z_]+)\}', lambda match: values[match[1]], template)


def command(cwd: Path, *argv: str, ok=(0,)) -> str | None:
    try:
        run = subprocess.run(argv, cwd=cwd, capture_output=True, encoding='utf-8',
                             errors='replace', timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return run.stdout.strip() if run.returncode in ok else None


def pathspecs(value: str) -> list[str]:
    return [f':(top,glob){path}' for path in shlex.split(value)]


def github_json(checkout: Path, *argv: str):
    result = command(checkout, 'gh', *argv)
    try:
        return json.loads(result) if result else None
    except ValueError:
        return None


def github_facts(checkout: Path, repo: str, baseline: dt.date | None) -> tuple[list[str], str]:
    counts = []
    for label, qualifier in [('Open', 'is:open'), ('New', f'created:>={baseline}'),
                             ('Closed', f'is:closed closed:>={baseline}')]:
        data = None
        if repo and (label == 'Open' or baseline):
            data = github_json(checkout, 'api', '--method', 'GET', 'search/issues',
                               '-f', f'q=repo:{repo} is:issue {qualifier}')
        count = 'unknown'
        if isinstance(data, dict) and not data.get('incomplete_results') and isinstance(data.get('total_count'), int):
            count = str(data['total_count'])
        counts.append(f'- {label} issues: {count}')
    merged = 'Merged PRs: unknown (no baseline or GitHub data unavailable).'
    if repo and baseline:
        data = github_json(checkout, 'pr', 'list', '-R', repo, '--state', 'merged',
                           '--search', f'merged:>={baseline}', '--limit', '1000', '--json', 'number,mergedAt')
        if isinstance(data, list):
            rows = sorted(data, key=lambda row: row['mergedAt'])
            merged = 'Merged PRs: ' + (', '.join(f"#{row['number']}" for row in rows) or 'none')
            if len(rows) == 1000:
                merged += ' (may be truncated at 1,000)'
    return counts, merged


def recent_date(mmdd: str, today: dt.date) -> dt.date:
    for year in range(today.year, today.year - 9, -1):
        try:
            candidate = dt.date.fromisoformat(f'{year}-{mmdd[:2]}-{mmdd[2:]}')
        except ValueError:
            continue
        if candidate < today:
            return candidate
    raise ValueError(f'not a valid MMDD baseline: {mmdd}')


def round_date(folder: Path) -> dt.date | None:
    context = folder / 'CONTEXT.md'
    stamp = re.search(r'^Round date: (\d{4}-\d{2}-\d{2})$', read(context), re.M) if context.is_file() else None
    return dt.date.fromisoformat(stamp[1]) if stamp else None


def prior_rounds(root: Path, today: dt.date) -> dict[dt.date, Path]:
    rounds = {}
    for folder in (root / 'reports').glob('review-[0-9][0-9][0-9][0-9]'):
        if (folder / 'SUMMARY.md').is_file():
            date = round_date(folder)
            if date and date < today and folder.name == date.strftime('review-%m%d'):
                rounds[date] = folder
    return rounds


def prepare(args, root: Path, today: dt.date) -> None:
    setup = root / 'lanes' / 'review'
    setup.mkdir(parents=True, exist_ok=True)
    missing = [name for name in SKELETONS if not (setup / name).exists()]
    if missing:
        for name in missing:
            write_new(setup / name, SKELETONS[name])
            print(f'Created {setup / name}; follow the comments to fill it in.')
        print('Run prepare again after filling the review inputs.')
        return

    scope = re.sub(r'<!--.*?-->', '', read(setup / 'portions.md'), flags=re.S)
    settings: dict[str, list[str]] = {}
    for key, value in re.findall(r'^- (Checkout|GitHub|Source|Area):[ \t]*(.+)$', scope, re.M):
        settings.setdefault(key, []).append(value.strip())
    if not settings.get('Checkout') or not settings.get('Source'):
        raise ValueError('fill Checkout and Source in portions.md before preparing the round')
    checkout = (root / Path(settings['Checkout'][0]).expanduser()).resolve()
    # Git pathspecs are relative to the product root, not the private folder.
    if command(checkout, 'git', 'rev-parse', '--show-prefix') != '':
        raise ValueError('Checkout in portions.md must be the root of the product checkout')
    sha = (command(checkout, 'git', 'rev-parse', '--verify', 'refs/remotes/origin/main^{commit}')
           or command(checkout, 'git', 'rev-parse', '--verify', 'refs/heads/main^{commit}'))
    if not sha:
        raise ValueError('no locally available origin/main or main in Checkout')
    repo = settings.get('GitHub', [''])[0]
    if not repo:
        origin = command(checkout, 'git', 'remote', 'get-url', 'origin') or ''
        match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)'
                             r'([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?', origin)
        repo = match[1] if match else ''
    if repo and not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('GitHub in portions.md must be owner/repo')

    mmdd = today.strftime('%m%d')
    round_dir = root / 'reports' / f'review-{mmdd}'
    if round_dir.exists():
        raise ValueError(f'round already exists: {round_dir}; keeping the existing files')
    previous = prior_rounds(root, today)
    baseline = recent_date(args.since, today) if args.since else max(previous, default=None)
    last = previous.get(baseline)
    if last is None and args.since:
        candidate = root / 'reports' / f'review-{args.since}'
        if (candidate / 'SUMMARY.md').is_file() and round_date(candidate) is None:
            last = candidate
            print(f'Using undated prior summary at {candidate}; confirm it is from {baseline}.')
    window = str(baseline) if baseline else 'no prior round'
    ledger_path = setup / 'LEDGER.md'
    ledger = re.sub(r'<!--.*?-->', '', read(ledger_path), flags=re.S)
    lines = [line for line in ledger.splitlines()
             if baseline and (match := re.match(r'^- (\d{4}-\d{2}-\d{2}) \| ', line))
             and str(baseline) <= match[1] <= str(today)]
    counts, merged = github_facts(checkout, repo, baseline)
    source = pathspecs(' '.join(settings['Source']))
    lines_at_main = command(checkout, 'git', 'grep', '-I', '-c', '-h', '-e', '^', sha, '--', *source, ok=(0, 1))
    counts.insert(0, f'- Main commit: `{sha}`')
    total = None if lines_at_main is None else sum(int(n) for n in lines_at_main.splitlines())
    earlier = re.search(r'^- Source lines: (\d+)', read(last / 'CONTEXT.md'), re.M) if last and (
        last / 'CONTEXT.md').is_file() else None
    delta = f' ({total - int(earlier[1]):+d} since {window})' if earlier and total is not None else ''
    counts.append(f'- Source lines: {total if total is not None else "unknown"}{delta}')
    counts.append('- Area commits (a commit may count in more than one area):')
    areas = []
    for item in settings.get('Area', []):
        name, sep, paths = item.partition('|')
        if not sep or not name.strip() or not paths.strip():
            raise ValueError('each Area in portions.md needs a name | paths')
        count = (command(checkout, 'git', 'rev-list', '--count', f'--since={baseline}T00:00:00Z',
                         sha, '--', *pathspecs(paths)) if baseline else None)
        areas.append((int(count) if count is not None else -1, name.strip(), paths.strip()))
    areas.sort(key=lambda area: -area[0])
    for count, name, paths in areas:
        counts.append(f'  - {name} ({paths}): {count if count >= 0 else "unknown"}')
    if not areas:
        counts.append('  - No areas configured in portions.md.')
    area = (f'{areas[0][1]} ({areas[0][2]})' if areas else 'select an area from the product')
    values = {'PROJECT': args.project, 'MMDD': mmdd, 'DATE': str(today), 'BASELINE': window,
              'CONTEXT_BASE': read(setup / 'CONTEXT-base.md').strip(),
              'LEDGER_LINES': '\n'.join(lines) or 'No dated decisions in this window.',
              'MERGED_PRS': merged, 'FACTS': '\n'.join(counts), 'REPO': repo or 'the product repository',
              'SHA': sha, 'AREA': area}
    blocks = templates()
    values['PREAMBLE'] = render(blocks['preamble'], values).rstrip()
    portions = list(dict.fromkeys(args.portions))
    context = round_dir / 'CONTEXT.md'
    drafts = {context: render(blocks['context'], values)}
    drafts.update({round_dir / f'{portion}.md': render(blocks[portion], values) for portion in portions})
    round_dir.mkdir(mode=0o700, parents=True)
    for path, text in drafts.items():
        write_new(path, text)
    print(f'Prepared {round_dir}; review the drafts before starting any lanes.')
    for portion in portions:
        if portion == 'verify':
            print('Verify runs after the primary reports; fill the tables in verify.md first.')
            continue
        inputs = [context, ledger_path]
        if last:
            inputs.append(last / 'SUMMARY.md')
        if portion in ('issues', 'simplicity', 'owner-trips'):
            folders = ([last] if last else []) + [folder for date, folder in sorted(previous.items(), reverse=True)
                                                  if baseline and date < baseline]
            prior = next((folder / f'{portion}-report.md' for folder in folders
                          if (folder / f'{portion}-report.md').is_file()), None)
            if prior:
                inputs.append(prior)
        argv = ['lane', 'start', args.project, '--harness', 'claude', '--prompt', str(round_dir / f'{portion}.md')]
        for path in inputs:
            argv.extend(('--input', str(path)))
        print(shlex.join(argv))


def collect(round_dir: Path, portion: str, source: Path) -> None:
    content = source.read_bytes()
    text = content.decode('utf-8')
    words = len(text.split())
    cap = 600 if portion == 'verify' else 1500
    problems = []
    if words > cap:
        problems.append(f'{words} words exceeds the {cap}-word cap')
    top = re.search(r'^## Top 5[^\S\n]*\n(?:[ \t\r]*\n)*([^\n]+)', text, re.M)
    if not top or not top[1].strip() or top[1].lstrip().startswith('#'):
        problems.append('missing or empty ## Top 5 section')
    if problems:
        raise ValueError('; '.join(problems))
    dest = round_dir / f'{portion}-report.md'
    with dest.open('xb') as stream:
        stream.write(content)
    print(f'Collected {dest} ({words} words).')


def summary(round_dir: Path, mmdd: str) -> None:
    quick = all((round_dir / f'{name}.md').is_file() for name in ('issues', 'verify')) and not any(
        (round_dir / f'{name}.md').is_file() for name in PRIMARY if name != 'issues')
    decisions = '' if quick else ('- D3 — Lane proposal: <!-- issue, size, routine or design-first, outcome -->\n'
                                   '- D4 — Design question: <!-- recommended option and alternatives -->\n'
                                   '- D5 — Owner action: <!-- action only the owner can take -->\n')
    dest = round_dir / 'SUMMARY.md'
    write_new(dest, render(templates()['summary'], {'MMDD': mmdd, 'FULL_DECISIONS': decisions}))
    print(f'Wrote {dest}.')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    prep = commands.add_parser('prepare', help='prepare review context and prompts; print start lines')
    prep.add_argument('project')
    prep.add_argument('--portions', nargs='+', choices=PORTIONS, default=DEFAULT)
    prep.add_argument('--since', metavar='MMDD')
    copy = commands.add_parser('collect', help='validate and copy one finished report')
    outline = commands.add_parser('summary', help='write a numbered summary skeleton')
    for sub in (copy, outline):
        sub.add_argument('project')
        sub.add_argument('mmdd', metavar='MMDD')
    copy.add_argument('portion', choices=PORTIONS + SPLIT)
    copy.add_argument('report', type=Path)
    args = parser.parse_args(argv)
    today = dt.datetime.now(dt.timezone.utc).date()
    try:
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', args.project):
            raise ValueError('expected a project name, not a path')
        root = Path.home() / f'{args.project}-local'
        if not root.is_dir():
            raise ValueError(f'project folder not found: {root}')
        mmdd = args.since if args.action == 'prepare' else args.mmdd
        if mmdd is not None:
            if not re.fullmatch(r'[0-9]{4}', mmdd):
                raise ValueError('expected MMDD (four digits)')
            recent_date(mmdd, today)
        if args.action == 'prepare':
            prepare(args, root, today)
        else:
            round_dir = root / 'reports' / f'review-{mmdd}'
            if not (round_dir / 'CONTEXT.md').is_file():
                raise ValueError(f'no prepared round: {round_dir}')
            if args.action == 'collect':
                collect(round_dir, args.portion, args.report)
            else:
                summary(round_dir, mmdd)
    except (OSError, ValueError) as error:
        print(f'review_round: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
