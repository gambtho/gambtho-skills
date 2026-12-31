"""Normalize a whole GitHub pull-request URL without interpreting its suffix."""
import re


_URL = re.compile(
    r'https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+)/pull/([0-9]{1,10})'
    r'(?:/(?:files|commits))?/?(?:\?[^\s\x00-\x1f\x7f#]*)?(?:#[^\s\x00-\x1f\x7f]*)?'
)


def normalize_pr_url(text: str) -> tuple[str, int] | None:
    match = _URL.fullmatch(text)
    if match:
        repo, digits = match.groups()
        number = int(digits)
        if repo.split('/')[1] not in ('.', '..') and 0 < number <= 2**31 - 1:
            return repo, number
    return None
