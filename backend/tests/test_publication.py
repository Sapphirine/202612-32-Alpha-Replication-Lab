"""Publication checks operate offline and inspect staged content, not only disk files."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

from app.config import ROOT

spec = importlib.util.spec_from_file_location('publication_check', ROOT / 'scripts/check_public_repo.py')
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


@pytest.mark.parametrize('name', [
    '.env', '.env.production', 'runtime/study.json', 'data.sqlite3',
    'main.py.before-test', 'private.pdf', '.venv/package.py', '__MACOSX/data',
])
def test_private_paths_are_blocked(name):
    assert checker.path_issues(Path(name))


def test_empty_template_is_not_a_secret():
    assert checker.content_issues(Path('.env.example'), b'OPENAI_API_KEY=\nOPENAI_MODEL=\nQC_API_TOKEN=\n') == []


def test_config_code_is_not_mistaken_for_an_environment_assignment():
    text = b'qc_api_token=os.getenv("QC_API_TOKEN", "")\n'
    assert checker.content_issues(Path('config.py'), text) == []


def test_nonplaceholder_environment_secret_is_blocked():
    name = 'QC_' + 'API_TOKEN'
    text = (name + '=' + 'z' * 40).encode()
    assert 'non-placeholder environment credential' in checker.content_issues(Path('notes.md'), text)


def test_key_pattern_is_blocked_without_printing_value():
    key = 'sk-' + 'x' * 40
    issues = checker.content_issues(Path('notes.md'), key.encode())
    assert 'OpenAI-style key' in issues
    assert key not in str(issues)


def test_release_mode_detects_ignored_runtime(tmp_path):
    (tmp_path / 'runtime').mkdir()
    (tmp_path / 'runtime' / 'sample.json').write_text('{}')
    _, findings = checker.scan(tmp_path, release=True)
    assert findings


def test_staged_mode_reads_index_not_sanitized_working_copy(tmp_path):
    if not shutil.which('git'):
        pytest.skip('Git is required to exercise the actual index')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    secret = 'sk-' + 'y' * 40
    path = tmp_path / 'notes.txt'
    path.write_text(secret)
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'notes.txt'], check=True)
    path.write_text('safe working copy')
    _, findings = checker.scan(tmp_path, staged=True)
    assert any(rule == 'OpenAI-style key' for _, rule in findings)
    assert secret not in str(findings)


def test_git_ignore_excludes_credentials_and_runtime(tmp_path):
    if not shutil.which('git'):
        pytest.skip('Git is required to exercise ignore rules')
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / '.gitignore').write_bytes((ROOT / '.gitignore').read_bytes())
    paths = ['.env', '.env.local', '.venv/bin/python', 'runtime/research.sqlite3', 'x.py.before-copy', '.DS_Store']
    result = subprocess.run(
        ['git', '-C', str(tmp_path), 'check-ignore', '--stdin'],
        input='\n'.join(paths)+'\n', text=True, capture_output=True, check=True,
    )
    assert set(result.stdout.splitlines()) == set(paths)
    result = subprocess.run(['git', '-C', str(tmp_path), 'check-ignore', '.env.example'], capture_output=True)
    assert result.returncode == 1


def test_saved_public_sample_matches_all_five_means():
    import csv
    import json
    import math
    folder = ROOT / 'examples' / '2021_results'
    summary = json.loads((folder / 'summary.json').read_text())
    with (folder / 'portfolio_monthly.csv').open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    assert [r['month'] for r in rows] == [f'2021-{month:02}' for month in range(1, 13)]
    for label in ('gross', 'low', 'primary', 'high', 'stress'):
        observed = math.fsum(float(r['net_' + label]) for r in rows) / len(rows)
        assert math.isclose(
            observed, summary['statistics']['ARL.Mean.' + label],
            abs_tol=1e-9, rel_tol=1e-7,
        )
    assert summary['statistics']['ARL.MeanTest.Status'] == 'INSUFFICIENT_DATA'
    assert not {'remote', 'paper_analysis', 'study_id', 'fingerprint', 'account_binding'} & summary.keys()
