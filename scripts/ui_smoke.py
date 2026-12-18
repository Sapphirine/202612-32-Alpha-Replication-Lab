"""Exercise the English UI against explicitly mocked providers; never use account keys."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import socket
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests"), str(ROOT / "quantconnect")]
for key in ("OPENAI_API_KEY", "OPENAI_MODEL", "QC_USER_ID", "QC_API_TOKEN", "QC_ORGANIZATION_ID"):
    os.environ[key] = ""
os.environ["QC_ENABLE_CLOUD"] = "false"
os.environ["FACTOR_DOWNLOAD_ENABLED"] = "false"


async def exercise() -> dict:
    import uvicorn
    from fastapi.testclient import TestClient
    from playwright.async_api import async_playwright
    from app.api.main import create_app
    from support.lab import create_lab

    checks = {}
    target = ROOT / "verification"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="alpha-ui-") as directory:
        rig = create_lab(Path(directory))
        app = create_app(rig.settings)
        app.state.studies = rig.studies
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
        ))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(.05)
        native_error = None
        with TestClient(app) as client:
            try:
                async with async_playwright() as browser_tools:
                    executable = os.getenv("TEST_BROWSER_EXECUTABLE") or shutil.which("chromium")
                    browser = await browser_tools.chromium.launch(executable_path=executable)
                    context = await browser.new_context(viewport={"width": 1440, "height": 1080})
                    page = await context.new_page()
                    try:
                        await page.goto(
                            f"http://127.0.0.1:{port}",
                            wait_until="networkidle",
                            timeout=10000,
                        )
                        native = True
                    except Exception as error:
                        native_error = str(error).splitlines()[0]
                        native = False
                    errors = []
                    delayed = {"path": None, "started": False}
                    if not native:
                        await page.close()
                        page = await context.new_page()
                        async def request_bridge(payload):
                            if payload["path"] == delayed["path"]:
                                delayed["started"] = True
                                await asyncio.sleep(1)
                            kwargs = {"headers": payload.get("headers", {})}
                            if payload.get("form"):
                                form = payload["form"]
                                kwargs["files"] = {"paper": (
                                    form["name"],
                                    base64.b64decode(form["bytes"]),
                                    "application/pdf",
                                )}
                                kwargs["data"] = {"options": form["options"]}
                            elif payload.get("body") is not None:
                                kwargs["content"] = payload["body"]
                            response = client.request(
                                payload.get("method", "GET"),
                                payload["path"],
                                **kwargs,
                            )
                            return {
                                "status": response.status_code,
                                "body": response.text,
                                "headers": dict(response.headers),
                            }
                        await page.expose_function("requestBridge", request_bridge)
                        await page.expose_function(
                            "digestBridge",
                            lambda data: list(hashlib.sha256(bytes(data)).digest()),
                        )
                        html = (ROOT / "frontend/index.html").read_text()
                        html = re.sub(r'<link[^>]*href="/assets/styles.css"[^>]*>', "", html)
                        html = re.sub(
                            r'<script[^>]*src="/assets/app.js"[^>]*>.*?</script>',
                            "",
                            html,
                            flags=re.S,
                        )
                        await page.set_content(html)
                        await page.add_style_tag(content=(ROOT / "frontend/assets/styles.css").read_text())
                        await page.evaluate('''() => {
                            const storage = new Map();
                            Object.defineProperty(window, 'sessionStorage', {value: {
                                getItem: key => storage.get(key) ?? null,
                                setItem: (key, value) => storage.set(key, value),
                                removeItem: key => storage.delete(key)
                            }});
                            Object.defineProperty(crypto, 'subtle', {value: {
                                digest: async (algorithm, buffer) => new Uint8Array(await window.digestBridge(Array.from(new Uint8Array(buffer)))).buffer
                            }});
                            Object.defineProperty(crypto, 'randomUUID', {value: () => {
                                const bytes = crypto.getRandomValues(new Uint8Array(16));
                                return Array.from(bytes).map(x => x.toString(16).padStart(2, '0')).join('');
                            }});
                            window.fetch = async (path, options = {}) => {
                                const payload = {path, method: options.method || 'GET', headers: options.headers || {}};
                                if (options.body instanceof FormData) {
                                    const file = options.body.get('paper');
                                    const bytes = new Uint8Array(await file.arrayBuffer());
                                    payload.form = {name: file.name, bytes: btoa(String.fromCharCode(...bytes)), options: options.body.get('options')};
                                } else if (options.body) payload.body = options.body;
                                const response = await window.requestBridge(payload);
                                return new Response(response.body, {status: response.status, headers: response.headers});
                            };
                        }''')
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        await page.add_script_tag(content=(ROOT / "frontend/assets/app.js").read_text())
                    else:
                        page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.wait_for_function("document.getElementById('submit').disabled === false")
                    checks["configuration_and_english_ui"] = await page.locator("h1").inner_text() == "From paper to a real-data test."
                    checks["no_manual_template_or_demo"] = await page.get_by_role(
                        "button",
                        name="Use JT1993 template",
                    ).count() == 0 and await page.get_by_role(
                        "button",
                        name="Load synthetic demo",
                    ).count() == 0
                    await page.locator("#check-qc").click()
                    await page.wait_for_function("document.getElementById('connection-message').textContent.includes('Authentication')")
                    checks["connection_check_is_read_only"] = rig.remote.count("projects/create") == 0
                    await page.locator("#paper").set_input_files({
                        "name": "offline-test-paper.pdf",
                        "mimeType": "application/pdf",
                        "buffer": rig.paper,
                    })
                    await page.locator("#consent").check()
                    await page.evaluate("() => { const form = document.getElementById('study-form'); form.dispatchEvent(new Event('submit', {cancelable:true})); form.dispatchEvent(new Event('submit', {cancelable:true})); }")
                    await page.wait_for_function("document.getElementById('monitor').hidden === false")
                    checks["duplicate_click_guard"] = len(rig.studies.list()) == 1
                    identity = rig.studies.list()[0]["id"]
                    for _ in range(100):
                        rig.pipeline.tick()
                        rig.clock.advance()
                        if rig.db.study(identity)["status"] in {"SUCCEEDED", "FAILED", "BLOCKED"}:
                            break
                    assert rig.db.study(identity)["status"] == "SUCCEEDED", rig.studies.detail(identity)
                    await page.wait_for_function(
                        "document.getElementById('results').hidden === false",
                        timeout=15000,
                    )
                    checks["automatic_analysis_and_result"] = len(rig.ai.calls) == 2 and rig.remote.count("backtests/create") == 1
                    checks["eight_evidence_fields"] = await page.locator("#evidence tr").count() == 8
                    checks["sixty_months_and_six_downloads"] = await page.locator("#monthly tr").count() == 60 and await page.locator("#downloads a").count() == 6
                    checks["no_fabricated_alpha"] = "unavailable" in (await page.locator("#alpha-message").inner_text())
                    for selector in ("main", "#results"):
                        await page.locator(selector).evaluate('''node => {
                            const notice = document.createElement('div'); notice.className = 'notice';
                            notice.textContent = 'OFFLINE UI TEST — invented paper and portfolio data; mocked AI and QC. Not market findings.';
                            node.prepend(notice);
                        }''')
                    await page.screenshot(path=str(target / "ui-workflow.png"), full_page=True)
                    await page.locator("#results").screenshot(path=str(target / "ui-results.png"))
                    await page.set_viewport_size({"width": 390, "height": 844})
                    checks["mobile_no_page_overflow"] = await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                    if not native:
                        second = rig.studies.create(
                            rig.request.model_copy(update={
                                "start_month": "2016-01",
                                "end_month": "2020-12",
                            }),
                            rig.paper,
                            "second-test-paper.pdf",
                            "ui-second-study",
                        )
                        for _ in range(100):
                            rig.pipeline.tick()
                            rig.clock.advance()
                            if rig.db.study(second["id"])["status"] == "SUCCEEDED":
                                break
                        await page.locator("#refresh").click()
                        await page.get_by_role(
                            "button",
                            name="second-test-paper.pdf",
                            exact=False,
                        ).wait_for()
                        delayed["path"] = f"/api/studies/{identity}/results"
                        await page.get_by_role(
                            "button",
                            name="offline-test-paper.pdf",
                            exact=False,
                        ).click()
                        for _ in range(50):
                            if delayed["started"]:
                                break
                            await asyncio.sleep(.02)
                        assert delayed["started"]
                        await page.get_by_role(
                            "button",
                            name="second-test-paper.pdf",
                            exact=False,
                        ).click()
                        await page.wait_for_function(
                            "id => document.querySelector('#downloads a')?.href.includes(id)",
                            arg=second["id"],
                        )
                        await asyncio.sleep(1.2)
                        checks["late_results_do_not_replace_selected_study"] = second["id"] in await page.locator("#run-identity").inner_text() and second["id"] in await page.locator("#downloads a").first.get_attribute("href")
                    checks["no_javascript_errors"] = not errors
                    await browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=10)
    if not all(checks.values()):
        raise AssertionError(checks)
    return {
        "checks": checks, "passed": len(checks),
        "transport": "native local HTTP with mocked providers" if native else "DOM plus in-process API bridge; mocked providers",
        "native_navigation_error": native_error, "live_model_or_quantconnect": False,
        "note": "No administrator browser policy was modified. Component shims are test-only, not production code.",
    }


if __name__ == "__main__":
    report = asyncio.run(exercise())
    (ROOT / "verification/ui-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
