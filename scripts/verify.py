"""Run offline verification without exposing secrets or submitting remote compute."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    output = ROOT / "verification"
    output.mkdir(exist_ok=True)
    steps = [
        ("publication", [sys.executable, "scripts/check_public_repo.py"]),
        ("dependencies", [sys.executable, "scripts/doctor.py"]),
        (
            "python_syntax",
            [
                sys.executable,
                "-m",
                "compileall",
                "-q",
                "backend",
                "quantconnect",
                "scripts",
                "run_local.py",
            ],
        ),
        (
            "tests",
            [sys.executable, "-m", "pytest", "-q", "--junitxml=verification/local-tests.xml"],
        ),
        ("launcher", [sys.executable, "scripts/launcher_smoke.py"]),
    ]
    results = []
    with tempfile.TemporaryDirectory(prefix="alpha-verification-") as folder:
        env = dict(os.environ)
        env.update({key: "" for key in (
            "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_VERIFIER_MODEL", "QC_USER_ID", "QC_API_TOKEN", "QC_ORGANIZATION_ID",
        )})
        env.update({
            "ALPHA_DATA_DIR": folder, "QC_ENABLE_CLOUD": "false",
            "FACTOR_DOWNLOAD_ENABLED": "false", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        })
        for name, command in steps:
            print(f"Checking {name}...", flush=True)
            with (output / f"local-{name}.log").open("w") as log:
                try:
                    completed = subprocess.run(
                        command,
                        cwd=ROOT,
                        env=env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=600,
                    )
                    code = completed.returncode
                except subprocess.TimeoutExpired:
                    code = 124
            results.append({"step": name, "exit_code": code, "log": f"local-{name}.log"})
            if code:
                print(f"Failed: inspect verification/local-{name}.log", file=sys.stderr)
                break
    report = {
        "checked_at": datetime.now(timezone.utc).isoformat(), "steps": results,
        "success": len(results) == len(steps) and all(item["exit_code"] == 0 for item in results),
        "live_model_and_cloud_calls": False,
    }
    (output / "local-validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
