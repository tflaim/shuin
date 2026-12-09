import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'team_board.py'
FIXTURES = Path(__file__).parent / 'fixtures' / 'team_board'
NOW = '2026-12-08T22:30:00Z'
FAIL_TIME = '2026-12-09T03:00:00Z'
SHA = '246e1f1c4e4966ab95470376c72d9e68ef17a95a'
ERROR = 'gh api repos/tflaim/shuin/issues?state=open&per_page=100&page=1: gh: Not Found (HTTP 404)'


@pytest.fixture
def board(tmp_path):
    output = tmp_path / 'output'
    output.mkdir()
    executable = tmp_path / 'gh'
    executable.write_text('#!' + sys.executable + '''
import json, os, re, sys
with open(os.environ['BOARD_CALLS'], 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
args = sys.argv[1:]
if len(args) != 4 or args[:3] != ['api', '-X', 'GET']:
    sys.stderr.write('only api -X GET is allowed\\n'); sys.exit(2)
match = re.fullmatch(r'repos/([^/]+/[^/]+)/(issues|pulls)\\?state=open&per_page=100&page=(\\d+)', args[3])
key = ':'.join((match[2], match[1], match[3])) if match else ''
route = json.load(open(os.environ['BOARD_ROUTES'])).get(key)
if route is None:
    sys.stderr.write('gh: Not Found (HTTP 404)\\n'); sys.exit(1)
sys.stdout.write(route.get('stdout', ''))
sys.stderr.write(route.get('stderr', ''))
sys.exit(route.get('rc', 0))
''')
    executable.chmod(0o755)
    routes = {}
    for repo in ('shuin', 'waybook'):
        for kind in ('issues', 'pulls'):
            routes[f'{kind}:tflaim/{repo}:1'] = {'stdout': (FIXTURES / f'{kind}-{repo}.json').read_text()}
    shutil.copyfile(FIXTURES / 'verdicts.jsonl', tmp_path / 'verdicts.jsonl')
    state = {'root': tmp_path, 'out': output / 'board.md', 'routes': routes}
    def run(*args, now=NOW, verdicts='verdicts.jsonl', repos='tflaim/waybook,tflaim/shuin'):
        routefile = tmp_path / 'routes.json'
        routefile.write_text(json.dumps(state['routes']))
        calls = tmp_path / 'calls.jsonl'
        calls.write_text('')
        env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ['PATH'], BOARD_ROUTES=str(routefile), BOARD_CALLS=str(calls))
        command = [sys.executable, str(SCRIPT), '--repos', repos, '--out', str(state['out']), '--now', now]
        if verdicts is not None:
            command += ['--verdicts', verdicts]
        result = subprocess.run(command + list(args), check=False, cwd=tmp_path, env=env, capture_output=True, text=True)
        state['calls'] = [json.loads(line) for line in calls.read_text().splitlines()]
        return result
    state['run'] = run
    yield state
    assert set(output.iterdir()) <= {output / 'board.md'}


def test_golden_and_determinism(board):
    for repos in ('tflaim/waybook,tflaim/shuin', 'tflaim/waybook,tflaim/shuin', 'tflaim/shuin,tflaim/waybook'):
        result = board['run'](repos=repos)
        assert (result.returncode, result.stdout, result.stderr) == (0, '', '')
        assert board['out'].read_bytes() == (FIXTURES / 'expected-board.md').read_bytes()
        assert sorted(board['calls']) == sorted([
            ['api', '-X', 'GET', f'repos/tflaim/{repo}/{kind}?state=open&per_page=100&page=1']
            for repo in ('shuin', 'waybook') for kind in ('issues', 'pulls')])


def single(board, labels=()):
    pr = dict(json.loads((FIXTURES / 'pulls-shuin.json').read_text())[1], title='Example', labels=[{'name': x} for x in labels])
    board['routes'] = {'issues:tflaim/shuin:1': {'stdout': '[]'}, 'pulls:tflaim/shuin:1': {'stdout': json.dumps([pr])}}


@pytest.mark.parametrize(('labels', 'stage'), [([], 'unstaged'), *[([f'stage:{x}'], x) for x in ('needs-thomas', 'blocked', 'verifying', 'building', 'brief')], (['stage:brief', 'stage:blocked'], 'conflict'), (['stage:bogus'], 'unstaged'), (['stage:brief', 'enhancement'], 'brief')])
def test_stages(board, labels, stage):
    single(board, labels)
    assert board['run'](repos='tflaim/shuin', verdicts=None).returncode == 0
    text = board['out'].read_text()
    assert f'| {stage} | 0 | 1 |\n' in text
    assert f'| tflaim/shuin | draft | 19 | {stage} | n/a | 246e1f1c | - | 2026-12-06T00:07:31Z | {",".join(sorted(labels)) or "-"} | Example | https://github.com/tflaim/shuin/pull/19 |\n' in text


def verdict(**changes):
    return dict({'event': 'verdict', 'ts': '2026-12-05T23:41:59-05:00', 'repo': 'tflaim/shuin', 'pr': 19, 'head': SHA, 'verdict': 'PASS'}, **changes)


@pytest.mark.parametrize(('rows', 'expected', 'sha', 'skipped'), [
    ([verdict(verdict=v)], v, SHA[:8], 0) for v in ('PASS', 'FAIL', 'BLOCKED')
] + [
    ([verdict(head='a'*40)], 'stale:PASS', 'aaaaaaaa', 0),
    ([verdict(head='a'*40, verdict='FAIL'), verdict()], 'PASS', SHA[:8], 0),
    ([verdict(), verdict(verdict='FAIL')], 'FAIL', SHA[:8], 0),
    ([], 'none', '-', 0),
    ([{k:v for k,v in verdict(pr_url='https://github.com/tflaim/shuin/pull/19').items() if k not in ('repo','pr')}], 'PASS', SHA[:8], 0),
    ([verdict(pr='19')], 'PASS', SHA[:8], 0),
    ([verdict(event='queued')], 'none', '-', 0),
    ([verdict(verdict='pass')], 'none', '-', 1),
    ([verdict(), verdict(head='a'*40, ts='2026-12-07T00:00:00Z')], 'PASS', SHA[:8], 0),
    ([verdict(ts='2026-12-05T23:00:00-05:00'), verdict(ts='2026-12-06T03:30:00Z', verdict='FAIL')], 'PASS', SHA[:8], 0),
    (['bad json', [], verdict(pr=None)], 'none', '-', 3),
    *[([verdict(**change)], 'none', '-', 1) for change in ({'ts': '2026-12-05T23:41:59'}, {'ts': 'broken'}, {'head': SHA.upper()}, {'verdict': 'BAD TOKEN'})],
    ([verdict(verdict='NEEDS_REVIEW')], 'NEEDS_REVIEW', SHA[:8], 0),
    *[([{k: v for k, v in verdict(pr_url='https://github.com/tflaim/shuin/pull/19').items() if k != field}], 'PASS', SHA[:8], 0) for field in ('repo', 'pr')],
])
def test_verdict_selection(board, rows, expected, sha, skipped):
    single(board)
    (board['root'] / 'verdicts.jsonl').write_text(''.join((row if isinstance(row, str) else json.dumps(row)) + '\n' for row in rows))
    assert board['run'](repos='tflaim/shuin').returncode == 0
    text = board['out'].read_text()
    assert f'verdicts: verdicts.jsonl skipped={skipped}\n' in text
    assert f'| tflaim/shuin | draft | 19 | unstaged | {expected} | 246e1f1c | {sha} |' in text


def test_without_ledger(board):
    assert board['run'](verdicts=None).returncode == 0
    text = board['out'].read_text()
    assert 'verdicts: none skipped=0\n' in text
    assert text.count(' | n/a | ') == 5
    assert text.count(' | - | - | - | ') == 3


@pytest.mark.parametrize(('prior', 'fixture'), [('expected-board.md', 'stale-old-board.md'), ('old-handwritten.md', 'stale-handwritten.md'), (None, 'stale-no-old.md')])
def test_failed_refresh_and_recovery(board, prior, fixture):
    if prior:
        board['out'].write_bytes((FIXTURES / prior).read_bytes())
    routes = board['routes'].copy()
    del board['routes']['issues:tflaim/shuin:1']
    result = board['run'](now=FAIL_TIME)
    assert (result.returncode, result.stdout, result.stderr) == (1, '', 'team-board: ' + ERROR + '\n')
    assert board['out'].read_bytes() == (FIXTURES / fixture).read_bytes()
    if prior == 'expected-board.md':
        assert board['run'](now='2026-12-09T04:00:00Z').returncode == 1
        assert board['out'].read_bytes() == (FIXTURES / 'stale-replaced.md').read_bytes()
    board['routes'] = routes
    assert board['run']().returncode == 0
    assert board['out'].read_bytes() == (FIXTURES / 'expected-board.md').read_bytes()


@pytest.mark.parametrize(('kind', 'response'), [('issues', {'stdout': '{broken'}), ('pulls', {'stdout': '{}'}), ('issues', {'rc': 1, 'stderr': 'failed\n'}), ('pulls', None)])
def test_bad_github_response_preserves_board(board, kind, response):
    old = (FIXTURES / 'expected-board.md').read_text()
    board['out'].write_text(old)
    key = f'{kind}:tflaim/shuin:1'
    if response is None:
        del board['routes'][key]
    else:
        board['routes'][key] = response
    result = board['run'](now=FAIL_TIME)
    assert result.returncode == 1
    assert result.stdout == ''
    assert f'gh api repos/tflaim/shuin/{kind}?' in result.stderr
    text = board['out'].read_text()
    assert text.count('<!-- team-board stale -->') == 1
    assert text.split('<!-- /team-board stale -->\n', 1)[1] == old
    if response is None:
        assert result.stderr == 'team-board: gh api repos/tflaim/shuin/pulls?state=open&per_page=100&page=1: gh: Not Found (HTTP 404)\n'


def test_missing_ledger_before_github(board):
    board['out'].write_bytes((FIXTURES / 'expected-board.md').read_bytes())
    result = board['run'](now=FAIL_TIME, verdicts='missing.jsonl')
    assert (result.returncode, result.stdout, result.stderr) == (1, '', 'team-board: verdicts missing.jsonl: No such file or directory\n')
    assert board['calls'] == []
    assert board['out'].read_bytes() == (FIXTURES / 'stale-missing-ledger.md').read_bytes()


@pytest.mark.parametrize('repos', ['bad', 'acme/app,', '/app', 'acme/app/extra', ''])
def test_invalid_repos_have_no_effect(board, repos):
    result = board['run'](repos=repos)
    assert result.returncode == 2
    assert result.stdout == ''
    assert result.stderr.startswith('usage:')
    assert '--repos must be a comma-separated list of owner/name repositories' in result.stderr
    assert board['calls'] == []
    assert not board['out'].exists()


def test_docs_columns_match_published_board(board):
    assert board['run']().returncode == 0
    docs = (SCRIPT.parents[1] / 'docs' / 'team-board.md').read_text()
    columns = (FIXTURES / 'expected-board.md').read_text().split('## Items\n')[1].splitlines()[0].strip('| ').split(' | ')
    assert 'Items columns: ' + ', '.join(columns) in docs


def test_pagination_keeps_every_issue_and_pr(board):
    issue_template = json.loads((FIXTURES / 'issues-shuin.json').read_text())[-1]
    pr_template = json.loads((FIXTURES / 'pulls-shuin.json').read_text())[1]
    board['routes'] = {}
    for kind, template, start in [('issues', issue_template, 1000), ('pulls', pr_template, 2000)]:
        rows = [dict(template, number=start + n, title=f'Item {start + n}', html_url=f'https://github.com/tflaim/shuin/{"issues" if kind == "issues" else "pull"}/{start + n}') for n in range(101)]
        for page, chunk in [(1, rows[:100]), (2, rows[100:])]:
            board['routes'][f'{kind}:tflaim/shuin:{page}'] = {'stdout': json.dumps(chunk)}
    assert board['run'](repos='tflaim/shuin', verdicts=None).returncode == 0
    text = board['out'].read_text()
    assert 'open: 202 (issues 101, prs 101)\n' in text
    assert len(board['calls']) == 4
    for n in range(101):
        assert f'| tflaim/shuin | issue | {1000+n} | unstaged | - | - | - |' in text
        assert f'| tflaim/shuin | draft | {2000+n} | needs-thomas | n/a | 246e1f1c | - |' in text


def test_pagination_limit_preserves_last_board(board):
    old = (FIXTURES / 'expected-board.md').read_text()
    board['out'].write_text(old)
    row = json.loads((FIXTURES / 'issues-shuin.json').read_text())[-1]
    board['routes'] = {f'issues:tflaim/shuin:{page}': {'stdout': json.dumps([dict(row, number=n+1) for n in range(100)])} for page in range(1, 22)}
    result = board['run'](repos='tflaim/shuin', now=FAIL_TIME)
    assert result.returncode == 1
    assert result.stderr
    assert len(board['calls']) <= 20
    assert 'pagination exceeded 20 pages' in result.stderr
    assert board['out'].read_text().split('<!-- /team-board stale -->\n', 1)[1] == old
    assert board['out'].read_text().count('<!-- team-board stale -->') == 1


@pytest.mark.parametrize('verdicts', ['missing.jsonl', '.'])
def test_ledger_failure_without_prior_board(board, verdicts):
    result = board['run'](verdicts=verdicts, now=FAIL_TIME)
    assert result.returncode == 1
    assert result.stdout == ''
    assert result.stderr == f'team-board: verdicts {verdicts}: {"Is a directory" if verdicts == "." else "No such file or directory"}\n'
    assert board['calls'] == []
    text = board['out'].read_text()
    assert text.startswith('<!-- team-board stale -->\n> STALE: refresh failed at ' + FAIL_TIME)
    assert text.endswith('> No earlier board exists.\n<!-- /team-board stale -->\n')
    result = board['run'](verdicts=verdicts, now='2026-12-09T04:00:00Z')
    assert result.returncode == 1
    text = board['out'].read_text()
    assert text.count('<!-- team-board stale -->') == 1
    assert '2026-12-09T04:00:00Z' in text
    assert FAIL_TIME not in text


@pytest.mark.parametrize('ledger', ['verdicts.jsonl', 'missing.jsonl'])
@pytest.mark.parametrize('destination', ['missing-parent', 'directory'])
def test_unusable_output_leaves_no_files(board, ledger, destination):
    original = board['out']
    if destination == 'directory':
        original.mkdir()
    else:
        board['out'] = original.parent / 'missing' / 'board.md'
    result = board['run'](verdicts=ledger)
    assert result.returncode == 1
    assert result.stdout == ''
    assert result.stderr
    if destination == 'directory':
        assert list(original.iterdir()) == []
    else:
        assert not board['out'].exists()


@pytest.mark.skipif(os.geteuid() == 0, reason='root bypasses directory permissions')
@pytest.mark.parametrize('ledger', ['verdicts.jsonl', 'missing.jsonl'])
def test_readonly_destination_preserves_file(board, ledger):
    old = (FIXTURES / 'expected-board.md').read_bytes()
    board['out'].write_bytes(old)
    directory = board['out'].parent
    directory.chmod(0o555)
    try:
        result = board['run'](verdicts=ledger)
        assert result.returncode == 1
        assert result.stdout == ''
        assert result.stderr
        if ledger == 'missing.jsonl':
            assert 'could not write the stale banner' in result.stderr
        assert board['out'].read_bytes() == old
    finally:
        directory.chmod(0o755)


def test_missing_out_is_usage_error(board):
    result = subprocess.run([sys.executable, str(SCRIPT), '--repos', 'acme/app'], check=False, cwd=board['root'], capture_output=True, text=True)
    assert result.returncode == 2
    assert result.stdout == ''
    assert '--out' in result.stderr
    assert not board['out'].exists()


def test_missing_ledger_replaces_prior_stale_board(board):
    board['out'].write_bytes((FIXTURES / 'stale-old-board.md').read_bytes())
    result = board['run'](now='2026-12-09T04:00:00Z', verdicts='missing.jsonl')
    assert (result.returncode, result.stdout, result.stderr) == (1, '', 'team-board: verdicts missing.jsonl: No such file or directory\n')
    assert board['calls'] == []
    expected = (FIXTURES / 'stale-missing-ledger.md').read_text().replace(FAIL_TIME, '2026-12-09T04:00:00Z')
    assert board['out'].read_text() == expected


def test_empty_prior_file_is_no_earlier_board(board):
    board['out'].touch()
    del board['routes']['issues:tflaim/shuin:1']
    result = board['run'](now=FAIL_TIME)
    assert (result.returncode, result.stdout, result.stderr) == (1, '', 'team-board: ' + ERROR + '\n')
    assert board['out'].read_bytes() == (FIXTURES / 'stale-no-old.md').read_bytes()
