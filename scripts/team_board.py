#!/usr/bin/env python3
"""Render a read-only GitHub team board, keeping the last board on refresh failure."""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


class BoardError(Exception):
    pass


STAGES = ('needs-thomas', 'blocked', 'verifying', 'building', 'brief', 'conflict', 'unstaged')
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
PR_URL = re.compile(r'(?:https?://)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)\Z')
MARKER = '<!-- team-board schema=1 -->'


def one_line(value):
    return ' '.join(str(value).split())


def gh_get(path):
    try:
        proc = subprocess.run(['gh', 'api', '-X', 'GET', path], capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BoardError(f'gh api {path}: {one_line(exc)}') from exc
    if proc.returncode:
        raise BoardError(f'gh api {path}: {one_line(proc.stderr.decode("utf-8", "replace")) or "request failed"}')
    try:
        data = json.loads(proc.stdout)
    except (ValueError, UnicodeError) as exc:
        raise BoardError(f'gh api {path}: invalid JSON') from exc
    if not isinstance(data, list):
        raise BoardError(f'gh api {path}: expected a JSON array')
    return data


def pages(path):
    result = []
    for page in range(1, 21):
        data = gh_get(f'{path}?state=open&per_page=100&page={page}')
        result.extend(data)
        if len(data) < 100:
            return result
    raise BoardError(f'gh api {path}: pagination exceeded 20 pages')


def read_verdicts(path):
    rows, skipped = {}, 0
    if path is None:
        return rows, skipped
    try:
        text = Path(path).read_text(encoding='utf-8')
    except OSError as exc:
        raise BoardError(f'verdicts {path}: {exc.strerror}') from exc
    except UnicodeError as exc:
        raise BoardError(f'verdicts {path}: invalid UTF-8') from exc
    for line_number, line in enumerate(text.splitlines()):
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError()
            if row.get('event') != 'verdict':
                continue
            repo, pr = row.get('repo'), row.get('pr')
            match = PR_URL.fullmatch(str(row.get('pr_url', '')))
            if repo is None and match:
                repo = match[1]
            if pr is None and match:
                pr = match[2]
            if not isinstance(repo, str) or not REPO.fullmatch(repo):
                raise ValueError()
            if isinstance(pr, bool) or not isinstance(pr, (int, str)) or not re.fullmatch(r'[0-9]+', str(pr)) or int(pr) < 1:
                raise ValueError()
            head, verdict = row.get('head'), row.get('verdict')
            if not isinstance(head, str) or not re.fullmatch(r'[0-9a-f]{40}', head):
                raise ValueError()
            if not isinstance(verdict, str) or not re.fullmatch(r'[A-Z][A-Z_-]*', verdict):
                raise ValueError()
            timestamp = dt.datetime.fromisoformat(row['ts'])
            if timestamp.utcoffset() is None:
                raise ValueError()
            rows.setdefault((repo, int(pr)), []).append((timestamp, line_number, head, verdict))
        except (ValueError, TypeError, KeyError, OverflowError):
            skipped += 1
    return rows, skipped


def collect(repos, verdicts):
    items = []
    for repo in repos:
        for resource in ('issues', 'pulls'):
            for row in pages(f'repos/{repo}/{resource}'):
                if resource == 'issues' and 'pull_request' in row:
                    continue
                labels = sorted(label['name'] for label in row.get('labels', []))
                stages = [label[6:] for label in labels if label.startswith('stage:') and label[6:] in STAGES[:5]]
                stage = stages[0] if len(stages) == 1 else 'conflict' if stages else 'unstaged'
                kind = 'issue' if resource == 'issues' else 'draft' if row.get('draft') else 'pr'
                head = row.get('head', {}).get('sha') if kind != 'issue' else None
                verdict, verdict_sha = ('-', '-') if kind == 'issue' else ('n/a', '-') if verdicts is None else ('none', '-')
                candidates = (verdicts or {}).get((repo, row['number']), [])
                if kind != 'issue' and candidates:
                    matching = [entry for entry in candidates if entry[2] == head]
                    latest = max(matching or candidates)
                    verdict, verdict_sha = ('' if matching else 'stale:') + latest[3], latest[2][:8]
                items.append(dict(
                    repo=repo, kind=kind, number=row['number'], title=row['title'],
                    url=row['html_url'], stage=stage, labels=labels, head_sha=head,
                    verdict=verdict, verdict_sha=verdict_sha, updated_at=row['updated_at'],
                ))
    return items


def render(items, repos, verdict_path, skipped, now):
    issues = sum(item['kind'] == 'issue' for item in items)
    lines = [
        MARKER, '# Team board', 'schema: team-board/1',
        f'generated_at: {now}', f'repos: {" ".join(repos)}',
        f'verdicts: {verdict_path if verdict_path is not None else "none"} skipped={skipped}',
        f'open: {len(items)} (issues {issues}, prs {len(items) - issues})',
        '', '## Counts', '| stage | issues | prs |', '|---|---|---|',
    ]
    for stage in STAGES:
        selected = [item for item in items if item['stage'] == stage]
        count = sum(item['kind'] == 'issue' for item in selected)
        lines.append(f'| {stage} | {count} | {len(selected) - count} |')
    lines.extend([
        '', '## Items',
        '| repo | kind | number | stage | verdict | head | verdict_sha | updated_at | labels | title | url |',
        '|---|---|---|---|---|---|---|---|---|---|---|',
    ])
    for item in sorted(items, key=lambda item: (STAGES.index(item['stage']), item['repo'], item['number'])):
        values = [item[key] for key in ('repo', 'kind', 'number', 'stage', 'verdict')]
        labels = ','.join(item['labels']) or '-'
        escaped = [value.replace('|', r'\|').replace('\r', ' ').replace('\n', ' ')
                   for value in (labels, item['title'])]
        values.extend([
            (item['head_sha'] or '-')[:8], item['verdict_sha'], item['updated_at'],
            *escaped, item['url'],
        ])
        lines.append('| ' + ' | '.join(map(str, values)) + ' |')
    return '\n'.join(lines) + '\n'


def atomic_write(out, content):
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(prefix='.team-board-', dir=Path(out).parent)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(content.encode('utf-8') if isinstance(content, str) else content)
        os.replace(temporary, out)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def mark_stale(out, now, error):
    try:
        old = Path(out).read_bytes()
    except FileNotFoundError:
        old = b''
    previous_lines = old.splitlines(keepends=True)
    if previous_lines and previous_lines[0].rstrip(b'\r\n') == b'<!-- team-board stale -->':
        for index, line in enumerate(previous_lines[1:], 1):
            if line.rstrip(b'\r\n') == b'<!-- /team-board stale -->':
                old = b''.join(previous_lines[index + 1:])
                break
    lines = old.splitlines()
    if MARKER.encode() in lines:
        generated = next((line[len(b'generated_at: '):].decode('utf-8', 'replace') for line in lines if line.startswith(b'generated_at: ')), 'unknown')
        note = f'The board below is from the last successful run (generated_at {generated}).'
    elif old:
        note = 'The text below is an earlier file, not a board written by this script.'
    else:
        note = 'No earlier board exists.'
    banner = f'<!-- team-board stale -->\n> STALE: refresh failed at {now}: {one_line(error)}\n> {note}\n<!-- /team-board stale -->\n'
    atomic_write(out, banner.encode('utf-8') + old)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repos', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--verdicts')
    parser.add_argument('--now')
    args = parser.parse_args(argv)
    repos = sorted(set(args.repos.split(',')))
    if not all(REPO.fullmatch(repo) for repo in repos):
        parser.error('--repos must be a comma-separated list of owner/name repositories')
    if args.now is not None:
        try:
            if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', args.now):
                raise ValueError()
            dt.datetime.strptime(args.now, '%Y-%m-%dT%H:%M:%SZ')
        except ValueError:
            parser.error('--now must be a valid YYYY-MM-DDTHH:MM:SSZ timestamp')
    try:
        verdicts, skipped = read_verdicts(args.verdicts)
        items = collect(repos, verdicts if args.verdicts is not None else None)
        now = args.now or dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        content = render(items, repos, args.verdicts, skipped, now)
    except BoardError as exc:
        now = args.now or dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        print(f'team-board: {one_line(exc)}', file=sys.stderr)
        try:
            mark_stale(args.out, now, exc)
        except OSError as stale_error:
            print(f'team-board: could not write the stale banner: {one_line(stale_error)}', file=sys.stderr)
        return 1
    try:
        atomic_write(args.out, content)
    except OSError as exc:
        print(f'team-board: {one_line(exc)}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
