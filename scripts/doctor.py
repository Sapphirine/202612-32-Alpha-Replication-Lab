"""Report local runtime compatibility; never print credentials or make network calls."""
from __future__ import annotations

import importlib.metadata
import json
import platform
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def diagnose() -> dict:
    checks = []
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        if "==" not in line or line.startswith("#"):
            continue
        name, expected = line.strip().split("==", 1)
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            installed = None
        checks.append({
            "package": name,
            "expected": expected,
            "installed": installed,
            "matches": installed == expected,
        })
    return {
        "python": platform.python_version(), "python_supported": (3, 12) <= sys.version_info[:2] < (3, 14),
        "sqlite": sqlite3.sqlite_version, "platform": platform.platform(), "dependencies": checks,
        "note": "Local environment check, not a fresh installation or provider entitlement check.",
    }


if __name__ == "__main__":
    report = diagnose()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["python_supported"] and all(row["matches"] for row in report["dependencies"]) else 1)
