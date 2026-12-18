"""Exercise the real local launcher with remote credentials disabled."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def check_launcher() -> dict:
    credentials = (
        "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_VERIFIER_MODEL", "QC_USER_ID",
        "QC_API_TOKEN", "QC_ORGANIZATION_ID",
    )
    checks = {}
    with tempfile.TemporaryDirectory(prefix="alpha-launch-check-") as folder:
        runtime = Path(folder)
        env = dict(os.environ)
        env.update({key: "" for key in credentials})
        env.update({
            "ALPHA_DATA_DIR": str(runtime / "workspace"), "ALPHA_PORT": "auto",
            "QC_ENABLE_CLOUD": "false", "FACTOR_DOWNLOAD_ENABLED": "false",
            "PYTHONUNBUFFERED": "1", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
        })
        listener = socket.socket()
        try:
            listener.bind(("127.0.0.1", 8000))
            listener.listen(1)
            checks["owned_port_8000_listener"] = True
        except OSError:
            listener.close()
            listener = None
            checks["owned_port_8000_listener"] = False
        log = runtime / "launcher.log"
        with log.open("w") as output:
            process = subprocess.Popen(
                [sys.executable, "run_local.py", "--port", "auto"], cwd=ROOT,
                env=env, stdout=output, stderr=subprocess.STDOUT,
            )
            try:
                import re
                address = None
                with httpx.Client(timeout=2, trust_env=False) as client:
                    for _ in range(150):
                        if process.poll() is not None:
                            raise RuntimeError(log.read_text())
                        found = re.search(r"http://127\.0\.0\.1:(\d+)", log.read_text())
                        if found:
                            address = found.group(0)
                            try:
                                health = client.get(address + "/api/health")
                                if health.status_code == 200 and health.json()["worker_alive"]:
                                    break
                            except httpx.HTTPError:
                                pass
                        time.sleep(.2)
                    else:
                        raise RuntimeError("Launcher did not become healthy. " + log.read_text())
                    checks["actual_http_and_worker_heartbeat"] = health.json()["worker_alive"]
                    checks["no_unconfigured_execution"] = health.json()["ready"] is False
                    checks["port_conflict_avoided"] = not address.endswith(":8000")
                    home = client.get(address + "/")
                    checks["english_application_served"] = home.status_code == 200 and "AI extraction is mandatory" in home.text
                    checks["javascript_served"] = client.get(address + "/assets/app.js").status_code == 200
                    response = client.post(
                        address + "/api/demo/setup",
                        headers={"X-Alpha-Client": "local-ui"},
                    )
                    checks["removed_demo_route"] = response.status_code == 404
                    checks["listener_preserved"] = listener is None or listener.getsockname()[1] == 8000
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                checks["launcher_stopped"] = process.poll() is not None
                if listener is not None:
                    listener.close()
        checks.pop("owned_port_8000_listener")
    if not all(checks.values()):
        raise AssertionError(checks)
    return {
        "checks": checks,
        "passed": len(checks),
        "scope": "Real local HTTP and independent worker; no model or cloud call.",
    }


if __name__ == "__main__":
    report = check_launcher()
    target = ROOT / "verification/local-launcher.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
