"""Content checks, atomic file publication and path containment."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.domain.errors import LabError


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def digest(value: Any) -> str:
    return sha256(canonical(value))


def safe_path(root: Path, key: str) -> Path:
    target = (root / key).resolve()
    if not target.is_relative_to(root.resolve()) or target == root.resolve():
        raise LabError(
            "INVALID_STORAGE_KEY",
            "Storage path is outside the permitted directory.",
            400,
        )
    return target


def atomic_write(root: Path, key: str, content: bytes) -> Path:
    path = safe_path(root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def checked_read(root: Path, key: str, expected_hash: str) -> bytes:
    path = safe_path(root, key)
    if not path.is_file():
        raise LabError("INPUT_FILE_MISSING", "A frozen input file is missing.")
    content = path.read_bytes()
    if sha256(content) != expected_hash:
        raise LabError(
            "HASH_MISMATCH",
            "A frozen input or artifact changed on disk; re-import a new snapshot.",
        )
    return content
