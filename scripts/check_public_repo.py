"""Check publication candidates without printing secrets or contacting services."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 5 * 1024 * 1024
PRIVATE_PARTS = frozenset({
    '.venv', 'venv', 'env', 'runtime', 'recovered_results', 'private_data',
    '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '__MACOSX',
    '.idea', '.vscode', 'node_modules', 'htmlcov',
})
BINARY_SUFFIXES = frozenset({'.png', '.jpg', '.jpeg', '.webp', '.gif', '.ico'})
SECRET_PATTERNS = (
    ('OpenAI-style key', re.compile(rb'\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}')),
    ('GitHub-style token', re.compile(rb'\bgh[pousr]_[A-Za-z0-9_]{30,}')),
    ('GitHub fine-grained token', re.compile(rb'\bgithub_pat_[A-Za-z0-9_]{30,}')),
    ('AWS access key', re.compile(rb'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b')),
    ('Private-key material', re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')),
    ('Credential in URL', re.compile(rb'https?://[^\s/:]+:[^\s/@]+@')),
)
ENV_ASSIGNMENT = re.compile(
    r'(?m)^[ \t]*(?:export[ \t]+)?'
    r'(?:OPENAI_API_KEY|QC_API_TOKEN|GH_TOKEN|GITHUB_TOKEN|AWS_SECRET_ACCESS_KEY)'
    r'[ \t]*=[ \t]*[\"\']?([^\s\"\'\r\n#]+)'
)
LITERAL_ASSIGNMENT = re.compile(
    r'''(?i)\b(?:openai_api_key|qc_api_token|github_token|gh_token|api_key)["']?\s*[:=]\s*["']([^"'\r\n]+)'''
)
PLACEHOLDER_PREFIXES = ('your_', 'example_', 'placeholder', 'secret_', 'dummy_', 'offline_')


def placeholder(value: str) -> bool:
    text = value.strip().lower()
    return (
        not text
        or text.startswith(PLACEHOLDER_PREFIXES)
        or text in {'none', 'null', 'test', 'unused', 'redacted', '[redacted]'}
        or text.startswith('${')
    )


def path_issues(relative: Path) -> list[str]:
    parts = relative.parts
    name = relative.name
    suffix = relative.suffix.lower()
    issues = []
    if relative.is_absolute() or '..' in parts:
        issues.append('path escapes repository')
    if any(part in PRIVATE_PARTS or part.startswith('.venv-') for part in parts):
        issues.append('private/generated directory')
    if name == '.DS_Store' or name.startswith('._'):
        issues.append('OS metadata')
    if (name == '.env' or name.startswith('.env.')) and name != '.env.example':
        issues.append('private environment file')
    if suffix in {'.db', '.sqlite', '.sqlite3', '.pem', '.key', '.p12', '.pfx', '.pdf', '.zip', '.pyc', '.pyo'}:
        issues.append('private, licensed, binary archive, or generated file type')
    if re.search(r'\.(?:db|sqlite|sqlite3)-(?:wal|shm|journal)$', name):
        issues.append('database sidecar')
    if '.before-' in name or suffix in {'.bak', '.backup', '.swp', '.swo'} or name.endswith('~'):
        issues.append('ad-hoc backup/editor file')
    if name.startswith(('credentials', 'secrets')) and suffix == '.json':
        issues.append('private credential file')
    if relative.as_posix().startswith('verification/local-') or name.startswith('.coverage'):
        issues.append('local verification output')
    return issues


def content_issues(relative: Path, data: bytes) -> list[str]:
    issues = []
    if len(data) > MAX_BYTES:
        issues.append('file exceeds the publication review limit (5 MiB)')
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(data):
            issues.append(label)
    if relative.suffix.lower() not in BINARY_SUFFIXES:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            issues.append('unexpected non-UTF-8 source/data file')
        else:
            if any(not placeholder(m.group(1)) for m in ENV_ASSIGNMENT.finditer(text)):
                issues.append('non-placeholder environment credential')
            if any(not placeholder(m.group(1)) for m in LITERAL_ASSIGNMENT.finditer(text)):
                issues.append('non-placeholder credential literal')
            if re.search(r'/Users/[A-Za-z0-9_.-]+/', text):
                issues.append('personal machine path')
    return sorted(set(issues))


def git(root: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ['git', '-C', str(root), *args], capture_output=True, check=False
    )
    if completed.returncode:
        raise RuntimeError('Git command failed. Run from an initialized repository root.')
    return completed.stdout


def candidates(root: Path, staged: bool, release: bool):
    if staged:
        for item in git(root, 'ls-files', '--stage', '-z').split(b'\0'):
            if not item:
                continue
            meta, raw_path = item.split(b'\t', 1)
            mode, blob, stage = meta.decode('ascii').split()
            relative = Path(os.fsdecode(raw_path))
            if stage != '0':
                yield relative, b'', ['unresolved index conflict']
            elif mode in {'120000', '160000'}:
                yield relative, b'', ['symlink or submodule requires manual review']
            else:
                yield relative, git(root, 'cat-file', 'blob', blob), []
        return

    if not release and (root / '.git').exists():
        names = git(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard')
        paths = sorted({Path(os.fsdecode(name)) for name in names.split(b'\0') if name})
    else:
        paths = []
        for current, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d != '.git')
            if not release:
                dirs[:] = [d for d in dirs if d not in PRIVATE_PARTS and not d.startswith('.venv-')]
            for directory in list(dirs):
                path = Path(current) / directory
                if path.is_symlink():
                    paths.append(path.relative_to(root))
                    dirs.remove(directory)
            for name in names:
                relative = (Path(current) / name).relative_to(root)
                if not release and path_issues(relative):
                    continue
                paths.append(relative)
        paths.sort()
    for relative in paths:
        path = root / relative
        if path.is_symlink():
            yield relative, b'', ['symlink requires manual review']
        elif path.is_file():
            yield relative, path.read_bytes(), []


def scan(root: Path, *, staged: bool = False, release: bool = False) -> tuple[int, list[tuple[str, str]]]:
    count = 0
    findings = []
    for relative, data, extra in candidates(root, staged, release):
        count += 1
        issues = path_issues(relative) + content_issues(relative, data) + extra
        findings.extend((relative.as_posix(), issue) for issue in sorted(set(issues)))
    return count, findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--staged', action='store_true', help='Inspect actual Git-index blobs.')
    mode.add_argument('--release', action='store_true', help='Inspect all files, including ignored files.')
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        parser.error('Repository directory does not exist.')
    try:
        count, findings = scan(root, staged=args.staged, release=args.release)
    except (OSError, RuntimeError, ValueError):
        print('Unable to complete the publication scan. Check the path, permissions, and Git index.', file=sys.stderr)
        return 2
    if not count:
        print('No publication files were found.', file=sys.stderr)
        return 2
    for path, rule in findings:
        print(f'BLOCKED: {path}: {rule}')
    if findings:
        print(f'Publication check failed: {len(findings)} finding(s). Matched values are not printed.')
        return 1
    print(f'PASS: {count} publication files checked; no configured rule matched.')
    print('Heuristic scan only. Review staged changes, Git history and publication rights separately.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
