#!/usr/bin/env python3
"""Re-check PRs live before asking the human to merge, queue or look at them.

For each PR: live state, added lines by file type, simplification review verdict, and
reviews and unresolved thread comments since the last push. ASK requires complete size
and thread evidence and a recorded simplification review for large PRs, in addition to
an open, mergeable, unqueued, non-draft PR with no effective change request. Read-only; uses `gh`.

Exit 0: every PR is ASK. Exit 1: at least one is DON'T ASK or unknown. Exit 2: usage error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys

QUERY = '''query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){
  pullRequest(number:$number){url state isDraft mergeable mergeStateStatus isInMergeQueue mergedAt headRefOid baseRefOid reviewDecision
    commits(last:1){nodes{commit{oid committedDate}}}
    timelineItems(itemTypes:[HEAD_REF_FORCE_PUSHED_EVENT],last:1){nodes{... on HeadRefForcePushedEvent{createdAt}}}
    reviewThreads(first:100){nodes{isResolved comments(last:100){nodes{author{login} body createdAt}
      pageInfo{hasPreviousPage}}} pageInfo{hasNextPage}}}}}'''
FILES_QUERY = '''query($owner:String!,$name:String!,$number:Int!,$endCursor:String){
  repository(owner:$owner,name:$name){pullRequest(number:$number){headRefOid baseRefOid changedFiles
    files(first:100,after:$endCursor){nodes{path additions} pageInfo{hasNextPage endCursor}}}}}'''
SIMPLIFICATION_THRESHOLD = 150
FILE_KINDS = (
    ('generated', re.compile(r'(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|go\.sum|[^/]*\.lock)$'
                             r'|(^|/)(dist|build|vendor)/|\.pb\.go$|\.min\.')),
    ('docs', re.compile(r'\.md$')),
    ('tests', re.compile(r'_test\.|\.(test|spec)\.|(^|/)tests?/|(^|/)test_')),
)
TIMEOUT = 30
REF = re.compile(r'([\w.-]+/[\w.-]+)#(\d+)/?')
BARE = re.compile(r'#(\d+)')
PR_URL = re.compile(
    r'https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)/pull/([0-9]{1,10})'
    r'(?:/(?:files|commits))?/?(?:\?[^\s\x00-\x1f\x7f#]*)?(?:#[^\s\x00-\x1f\x7f]*)?'
)


def normalize_pr_url(text: str) -> tuple[str, int] | None:
    """Normalize a whole GitHub PR URL without interpreting its suffix."""
    match = PR_URL.fullmatch(text)
    if match:
        repo, digits = match.groups()
        number = int(digits)
        if repo.split('/')[1] not in ('.', '..') and 0 < number <= 2**31 - 1:
            return repo, number
    return None


class ReadError(Exception):
    """A read failed; the PR's state is unknown."""


def gh(args: list[str]) -> object:
    try:
        result = subprocess.run(['gh', *args], capture_output=True, text=True, timeout=TIMEOUT,
                                stdin=subprocess.DEVNULL, check=False)
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as error:
        raise ReadError(f'gh failed: {error.__class__.__name__}') from error
    if result.returncode != 0:
        first = (result.stderr.strip().splitlines() or ['no output'])[0][:200]
        raise ReadError(f'gh exited {result.returncode}: {first}')
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ReadError('gh returned malformed JSON') from error


def parse_ref(text: str, default_repo: str | None) -> tuple[str, int]:
    """`owner/repo#N`, a PR URL, or `#N` when exactly one default repo is known."""
    text = text.strip()
    match = REF.fullmatch(text)
    if match:
        return match[1], int(match[2])
    url = normalize_pr_url('https://github.com/' + text if '://' not in text else text)
    if url:
        return url
    match = BARE.fullmatch(text)
    if match and default_repo:
        return default_repo, int(match[1])
    if match:
        raise ValueError(f'ambiguous {text}: no single repository to resolve it against')
    raise ValueError(f'not a PR reference: {text}')


def when(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))


def unresolved_since(pr: dict, boundary: dt.datetime | None) -> list[dict]:
    """Unresolved thread comments at or after the push boundary; never hide truncation."""
    connection = pr['reviewThreads']
    if connection['pageInfo']['hasNextPage'] is not False:
        raise ReadError('review threads truncated; coverage unknown')
    found = []
    for thread in connection['nodes']:
        if thread['isResolved']:
            continue
        comments = thread['comments']
        if comments['pageInfo']['hasPreviousPage'] is not False:
            raise ReadError('review thread comments truncated; coverage unknown')
        for comment in comments['nodes']:
            created = when(comment.get('createdAt'))
            if boundary and created and created < boundary:
                continue
            body = re.sub(r'<!--.*?-->', '', comment.get('body') or '', flags=re.S).strip()
            excerpt = ' '.join(body.split())
            if len(excerpt) > 160:
                excerpt = f'{excerpt[:157]}...'
            found.append({'author': (comment.get('author') or {}).get('login', 'unknown'),
                          'created_at': comment.get('createdAt'), 'excerpt': excerpt or '(no body)'})
    return found


def change_request_reason(decision: str | None, reviews: list[dict], head: str) -> str | None:
    if decision == 'CHANGES_REQUESTED':
        return 'GitHub review decision: changes requested'
    if decision in ('APPROVED', 'REVIEW_REQUIRED'):
        return None

    # The REST endpoint returns reviews in chronological order, including across pages.
    latest = {}
    reason = 'changes requested since the last push'
    for review in reviews:
        state = review.get('state')
        if state not in ('APPROVED', 'CHANGES_REQUESTED'):
            continue
        reviewer = (review.get('user') or {}).get('login')
        if review.get('commit_id') == head and reviewer:
            latest[reviewer] = state
        elif state == 'CHANGES_REQUESTED':
            # Keep the push-boundary rule for other commits. Without a reviewer
            # identity, there's also no way to match a request to an approval.
            return reason
    return reason if 'CHANGES_REQUESTED' in latest.values() else None


def pr_size(query_args: list[str], head: str, base: str) -> dict[str, int]:
    """Count additions once per path, only with complete coverage at the observed head/base."""
    pages = gh(['api', '--slurp', '--paginate', 'graphql', '-f', f'query={FILES_QUERY}', *query_args])
    if not isinstance(pages, list) or not pages:
        raise ReadError('no changed-file pages')
    counts = dict(generated=0, docs=0, tests=0, product=0)
    seen = set()
    for index, page in enumerate(pages):
        if page.get('errors'):
            raise ReadError('GitHub returned changed-file errors')
        pr = page['data']['repository']['pullRequest']
        if (pr['headRefOid'], pr['baseRefOid']) != (head, base):
            raise ReadError('PR head or base changed while reading files; run again')
        files = pr['files']
        if files['pageInfo']['hasNextPage'] is not (index < len(pages) - 1):
            raise ReadError('changed-file pages are incomplete')
        if not isinstance(files['nodes'], list):
            raise ReadError('invalid changed-file list')
        for file in files['nodes']:
            path, additions = file['path'], file['additions']
            if not isinstance(path, str) or not path or type(additions) is not int or additions < 0:
                raise ReadError('invalid changed-file entry')
            if path in seen:
                raise ReadError('duplicate path in changed-file pages')
            seen.add(path)
            kind = next((kind for kind, pattern in FILE_KINDS if pattern.search(path)), 'product')
            counts[kind] += additions
    if type(pr['changedFiles']) is not int or len(seen) != pr['changedFiles']:
        raise ReadError('changed-file count does not match the file list')
    return counts


def check(repo: str, number: int, simplification_reviews: dict | None = None) -> dict:
    """One PR's live state, reviews since the last push and verdict. Never raises ReadError."""
    owner, name = repo.split('/', 1)
    row: dict = {'ref': f'{repo}#{number}', 'repo': repo, 'number': number, 'size': None,
                 'simplification_review': None, 'simplification_review_required': None}
    query_args = ['-f', f'owner={owner}', '-f', f'name={name}', '-F', f'number={number}']
    try:
        data = gh(['api', 'graphql', '-f', f'query={QUERY}', *query_args])
        pr = data['data']['repository']['pullRequest']  # type: ignore[index]
        if not pr:
            raise ReadError('pull request not found')
        pages = gh(['api', '--paginate', '--slurp', f'repos/{repo}/pulls/{number}/reviews'])
        reviews = [review for page in pages for review in page]  # type: ignore[union-attr]
    except (ReadError, KeyError, TypeError) as error:
        row.update(verdict="DON'T ASK", reason=f'unknown: {error}')
        return row
    head = pr['headRefOid']
    commits = pr['commits']['nodes']
    committed = when(commits[-1]['commit']['committedDate']) if commits else None
    forced = [when(n.get('createdAt')) for n in pr['timelineItems']['nodes'] if n]
    # The push boundary: the later of the head commit's date and the last force-push. A commit
    # date can precede its push, so this shows more reviews, never fewer.
    boundary = max([t for t in [committed, *forced] if t], default=None)
    since = [r for r in reviews if r.get('commit_id') == head
             or (boundary and when(r.get('submitted_at')) and when(r['submitted_at']) >= boundary)]
    row.update(url=pr['url'], state=pr['state'], draft=pr['isDraft'], mergeable=pr['mergeable'],
               merge_state=pr['mergeStateStatus'], queued=pr['isInMergeQueue'], merged_at=pr['mergedAt'],
               head=head, push_boundary=boundary.isoformat() if boundary else None,
               older_reviews=len(reviews) - len(since), unresolved_threads=[],
               reviews=[{'author': (r.get('user') or {}).get('login', 'unknown'), 'state': r.get('state'),
                         'submitted_at': r.get('submitted_at'), 'commit': r.get('commit_id'),
                         'body': r.get('body') or ''} for r in since])
    try:
        row['unresolved_threads'] = unresolved_since(pr, boundary)
        thread_coverage = 'complete'
    except (ReadError, KeyError, TypeError, ValueError) as error:
        thread_coverage = f'unknown: {error}'
    row['thread_coverage'] = thread_coverage
    row['simplification_review'] = (simplification_reviews or {}).get((repo.lower(), number, head))
    size_block = None
    try:
        row['size'] = pr_size(query_args, head, pr['baseRefOid'])
        row['simplification_review_required'] = row['size']['product'] >= SIMPLIFICATION_THRESHOLD
        if row['simplification_review_required'] and row['simplification_review'] is None:
            size_block = 'simplification review not recorded for this head'
    except (ReadError, KeyError, TypeError, AttributeError) as error:
        row['size_error'] = str(error)
        size_block = 'unknown product lines'
    if pr['state'] == 'MERGED':
        reason = f"merged {pr['mergedAt'] or ''}".strip()
    elif pr['state'] != 'OPEN':
        reason = pr['state'].lower()
    elif pr['isInMergeQueue']:
        reason = 'already in the merge queue'
    elif pr['isDraft']:
        reason = 'draft'
    elif pr['mergeable'] == 'CONFLICTING':
        reason = 'conflicting'
    elif pr['mergeable'] != 'MERGEABLE':
        reason = f"unknown: mergeable is {pr['mergeable']} (GitHub may still be computing; run again)"
    else:
        reason = change_request_reason(pr.get('reviewDecision'), since, head)
        if reason is None:
            if thread_coverage != 'complete':
                reason = thread_coverage
            elif size_block:
                reason = size_block
            else:
                row.update(verdict='ASK', reason=f"open, MERGEABLE, merge state {pr['mergeStateStatus']}")
                return row
    row.update(verdict="DON'T ASK", reason=reason)
    return row


def render(row: dict) -> str:
    size = row.get('size')
    summary = f"{row['verdict']} {row['ref']}: {row['reason']}; product lines: {size['product'] if size else 'unknown'}"
    if row.get('size_error'):
        summary += f" ({row['size_error']})"
    if row.get('simplification_review'):
        summary += f"; simplification review at {row['head']}: {row['simplification_review']}"
    elif row.get('simplification_review_required') and not row['reason'].startswith('simplification review not recorded'):
        summary += '; simplification review not recorded for this head'
    lines = [summary]
    if 'state' in row:
        lines.append(f"  {row['url']} state={row['state']} mergeable={row['mergeable']} "
                     f"merge_state={row['merge_state']} queued={row['queued']} head={row['head'][:12]}")
        lines.append(f"  reviews since the last push ({row['push_boundary'] or 'unknown'}): "
                     f"{len(row['reviews'])}; older: {row['older_reviews']}")
        for review in row['reviews']:
            lines.append(f"  - {review['author']} {review['state']} {review['submitted_at']} "
                         f"on {(review['commit'] or 'unknown')[:12]}")
            body = re.sub(r'<!--.*?-->', '', review['body'], flags=re.S).strip()
            lines.extend(f'    > {line}' for line in (body.splitlines() or ['(no body)']))
        thread_summary = (str(len(row['unresolved_threads'])) if row['thread_coverage'] == 'complete'
                          else row['thread_coverage'])
        lines.append(f"  unresolved review threads since the last push: {thread_summary}")
        for thread in row['unresolved_threads']:
            lines.append(f"  - {thread['author']} {thread['created_at']}: {thread['excerpt']}")
    return '\n'.join(lines)


def run(refs: list[str], default_repo: str | None = None,
        simplification_reviews: dict | None = None) -> list[dict]:
    rows = []
    for text in refs:
        try:
            repo, number = parse_ref(text, default_repo)
        except ValueError as error:
            rows.append({'ref': text, 'verdict': "DON'T ASK", 'reason': f'unknown: {error}'})
            continue
        rows.append(check(repo, number, simplification_reviews))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     epilog='Exit 0: all ASK; 1: some DON\'T ASK or unknown; 2: usage error.')
    parser.add_argument('refs', nargs='+', metavar='REF', help='owner/repo#N, a PR URL, or #N with --repo')
    parser.add_argument('--repo', help='repository for bare #N references')
    parser.add_argument('--json', action='store_true', help='print one JSON document, including size breakdowns')
    parser.add_argument('--simplification-review', action='append', default=[], metavar='REF@HEAD=VERDICT',
                        help='record a verdict for a specific PR and full head SHA (repeatable)')
    args = parser.parse_args(argv)
    if args.repo and not REF.fullmatch(f'{args.repo}#1'):
        parser.error('--repo must be owner/name')
    simplification_reviews = {}
    for item in args.simplification_review:
        subject, _, verdict = item.partition('=')
        ref, _, head = subject.rpartition('@')
        try:
            repo, number = parse_ref(ref, args.repo)
        except ValueError:
            parser.error('--simplification-review needs REF@HEAD=VERDICT')
        if not re.fullmatch(r'[0-9a-fA-F]{40}', head) or not verdict.strip() or not verdict.isprintable():
            parser.error('--simplification-review needs a full head SHA and a nonempty, single-line verdict')
        key = (repo.lower(), number, head.lower())
        if key in simplification_reviews:
            parser.error('duplicate --simplification-review for the same PR head')
        simplification_reviews[key] = verdict.strip()
    rows = run(args.refs, args.repo, simplification_reviews)
    if args.json:
        print(json.dumps({'version': 1, 'rows': rows}, indent=2))
    else:
        print('\n'.join(render(row) for row in rows))
    return 0 if all(row['verdict'] == 'ASK' for row in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
