"""Start the local API and one worker; stop both with Ctrl+C."""
from __future__ import annotations

import argparse
import errno
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


class StartupError(RuntimeError):
    """A startup failure that can be shown without a traceback."""


def parse_port(value: str) -> int | None:
    if value.strip().lower() == "auto":
        return None
    try:
        port = int(value)
    except ValueError:
        raise StartupError("Port must be 'auto' or an integer between 1024 and 65535.") from None
    if not 1024 <= port <= 65535:
        raise StartupError("Port must be 'auto' or an integer between 1024 and 65535.")
    return port


def choose_port(requested: int | None, preferred: int = 8000) -> int:
    candidates = [requested] if requested is not None else [*range(preferred, preferred + 11), 0]
    for candidate in candidates:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
                return probe.getsockname()[1]
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise StartupError("Cannot bind a local port. Check local network permissions.") from None
                if requested is not None:
                    raise StartupError(
                        f"Port {requested} is occupied. Stop the old launcher with Ctrl+C, "
                        "or run: python run_local.py --port auto"
                    ) from None
    raise StartupError("No local port is available.")


def stop_children(children: list[subprocess.Popen]) -> None:
    for child in children:
        if child.poll() is None:
            try:
                child.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            except (OSError, ProcessLookupError):
                pass
    for child in children:
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port",
        metavar="auto|NUMBER",
        help="Override ALPHA_PORT. Default: auto (prefer 8000, otherwise use a free port).",
    )
    args = parser.parse_args(argv)
    if not (3, 12) <= sys.version_info[:2] < (3, 14):
        print("Use Python 3.12 or 3.13. See QUICKSTART.md.", file=sys.stderr)
        return 2

    # Background shells can pass down ignored SIGINT handlers.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if os.name != "nt":
        signal.signal(signal.SIGTERM, signal.default_int_handler)

    root = Path(__file__).resolve().parent
    os.chdir(root)
    backend = str(root / "backend")
    sys.path.insert(0, backend)
    os.environ["PYTHONPATH"] = backend + (
        os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""
    )
    try:
        from dotenv import load_dotenv
    except ModuleNotFoundError:
        print("Dependencies are missing. Run: bash setup.sh", file=sys.stderr)
        return 2

    load_dotenv(root / ".env", override=False)
    try:
        requested = parse_port(args.port if args.port is not None else os.getenv("ALPHA_PORT", "auto"))
        port = choose_port(requested)
        from app.adapters.database import Database
        from app.config import Settings
        Database(Settings.from_env()).initialize()
    except (StartupError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except ModuleNotFoundError:
        print("Dependencies are incomplete. Run: bash setup.sh", file=sys.stderr)
        return 2

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["ALPHA_PORT"] = str(port)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    children: list[subprocess.Popen] = []
    try:
        children.append(subprocess.Popen(
            [sys.executable, "-m", "app.worker"], env=env, creationflags=flags,
        ))
        children.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", str(port)],
            env=env, creationflags=flags,
        ))
        if requested is None and port != 8000:
            print(f"Port 8000 is unavailable; using {port}. No other process was stopped.", flush=True)
        print(
            f"\nStarting Alpha Replication Lab at http://127.0.0.1:{port}\n"
            f"API contract: http://127.0.0.1:{port}/openapi.json\n"
            "Wait for 'Application startup complete', then open the address above.\n"
            "Keep this terminal open. Ctrl+C stops this local API and worker.\n",
            flush=True,
        )
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        failed = next((child for child in children if child.returncode not in (0, None)), None)
        if failed:
            print("A local process stopped unexpectedly. Read the error above before restarting.", file=sys.stderr)
            return 1
        return 0
    except KeyboardInterrupt:
        print("\nStopping the local API and worker...", flush=True)
        return 0
    finally:
        stop_children(children)


if __name__ == "__main__":
    raise SystemExit(main())
