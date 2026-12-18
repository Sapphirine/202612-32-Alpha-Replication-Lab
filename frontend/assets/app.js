"use strict";
const $ = (id) => document.getElementById(id);
const terminal = new Set(["SUCCEEDED", "FAILED", "BLOCKED", "INTERRUPTED", "CANCELLED", "DETACHED"]);
const phaseProgress = {
    QUEUED: 2, PARSING: 8, EXTRACTING: 18, VERIFYING: 32, PREPARING: 45, UPLOADING: 52, COMPILING: 58, SUBMITTING: 60, RUNNING: 65, COLLECTING: 90, REPORTING: 96, SUCCEEDED: 100
};
let selected = sessionStorage.getItem("arl.study") || null;
let generation = 0;
let timer = null;
let controller = null;
let ready = false;
let pending = null;
let resultLoaded = null;
let submitting = false;

function text(id, value) {
    $(id).textContent = value ?? "";
}

function showError(error) {
    text("global-error", error.message || String(error));
    $("global-error").hidden = false;
}

function percent(value) {
    return typeof value === "number" && Number.isFinite(value) ? `${(value * 100).toFixed(3)}%` : "Unavailable";
}

function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value !== undefined) {
        node.textContent = value;
    }
    if (className) {
        node.className = className;
    }
    return node;
}

async function api(path, options = {}) {
    const headers = {
        "X-Alpha-Client": "local-ui", ...(options.headers || {})
    };
    if (options.body && !(options.body instanceof FormData)) {
        headers["Content-Type"] = "application/json";
    }
    const response = await fetch(path, {
        ...options, headers
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(data.error?.message || `Request failed (${response.status}).`);
    }
    return data;
}

async function health() {
    const state = await api("/api/health");
    ready = state.ready;
    text("version", state.version);
    text("ai-status", `AI: ${state.ai_configured ? "configured" : "required"}`);
    text("qc-status", `QuantConnect: ${state.qc_configured ? "configured" : "required"}`);
    text("worker-status", `Worker: ${state.worker_alive ? "online" : "not detected"}`);
    text("readiness", ready ? "Ready for account validation" : "Configuration required");
    $("configuration").hidden = ready;
    $("submit").disabled = !ready || submitting;
    $("check-qc").disabled = !state.qc_configured;
}

async function history() {
    const rows = await api("/api/studies");
    $("history").replaceChildren();
    if (!rows.length) {
        $("history").append(element("p", "No studies yet.", "small"));
    }
    for (const row of rows) {
        const container = element("div", undefined, "history-row");
        const open = element("button", row.paper_name, "quiet");
        open.append(element("small", `${row.request.start_month} to ${row.request.end_month}`));
        open.addEventListener("click", () => select(row.id));
        container.append(open, element("span", row.display_status));
        $("history").append(container);
    }
}

function renderAnalysis(bundle) {
    $("analysis").hidden = !bundle;
    if (!bundle) {
        return;
    }
    const analysis = bundle.analysis;
    text("paper-title", analysis.title);
    text("paper-question", analysis.research_question);
    text("paper-method", analysis.methodology);
    text("paper-findings", analysis.paper_findings);
    text("paper-sample", `Original sample: ${analysis.original_sample}`);
    $("evidence").replaceChildren();
    for (const [field, value] of Object.entries(analysis.rules)) {
        const row = element("tr");
        const quotes = analysis.evidence.filter((item) => item.field === field);
        row.append(element("td", field.replaceAll("_", " ")), element("td", String(value)), element("td", quotes.map((item) => `PDF p.${item.pdf_page}: “${item.quote}”`).join("\n")));
        $("evidence").append(row);
    }
}

function renderStudy(row) {
    $("monitor").hidden = false;
    text("run-status", row.display_status);
    text("run-identity", `${row.id} · ${row.paper_name}`);
    const progress = row.display_status === "RUNNING" ? 65 + 20 * row.cloud.progress : phaseProgress[row.display_status] || 0;
    $("progress").value = progress;
    const events = [...(row.events || []).map((event) => ({
            time: event.created_at, message: event.message
        })), ...(row.cloud_events || []).map((event) => ({
            time: event.created_at, message: event.payload.message
        }))].sort((a, b) => a.time.localeCompare(b.time));
    text("stage-message", events.at(-1)?.message || "Waiting for the worker.");
    $("events").replaceChildren(...events.map((event) => element("li", `${event.time} — ${event.message}`)));
    const error = row.error_message || row.cloud?.error_message;
    text("run-error", error ? `${row.error_code || row.cloud?.error_code}: ${error}` : "");
    $("run-error").hidden = !error;
    $("stop").hidden = terminal.has(row.status);
    $("stop").disabled = Boolean(row.cancel_requested);
    $("resume").hidden = row.display_status !== "PAUSED";
    $("recovery").hidden = row.display_status !== "NEEDS_RECONCILIATION";
    $("compile-id").parentElement.hidden = row.cloud?.request_inflight !== "create_compile";
    const pid = row.cloud?.project_id;
    $("qc-project").hidden = !Number.isInteger(pid);
    if (Number.isInteger(pid)) {
        $("qc-project").href = `https://www.quantconnect.com/project/${pid}`;
    }
    renderAnalysis(row.analysis);
}

function drawChart(months) {
    const svg = $("chart");
    svg.replaceChildren();
    let gross = 0, net = 0;
    const values = months.map((row) => {
        gross += row.net_gross;
        net += row.net_primary;
        return [gross, net];
    });
    if (!values.length || values.some((pair) => pair.some((x) => !Number.isFinite(x)))) {
        return;
    }
    const low = Math.min(0, ...values.flat()), high = Math.max(0, ...values.flat());
    const scale = Math.max(0.001, high - low);
    const projectY = (value) => 220 - 185 * (value - low) / scale;
    for (const [column, stroke] of [[0, "#193c56"], [1, "#176c62"]]) {
        const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
        line.setAttribute("points", values.map((pair, i) => `${65 + 810 * i / Math.max(1, values.length - 1)},${projectY(pair[column])}`).join(" "));
        line.setAttribute("fill", "none");
        line.setAttribute("stroke", stroke);
        line.setAttribute("stroke-width", "2.5");
        svg.append(line);
    }
    for (const [value, y] of [[high, 35], [low, 220]]) {
        const label = document.createElementNS("http://www.w3.org/2000/svg", "text");
        label.setAttribute("x", "4");
        label.setAttribute("y", String(y));
        label.setAttribute("font-size", "12");
        label.textContent = value.toFixed(2);
        svg.append(label);
    }
}

function renderResult(result, downloads) {
    $("results").hidden = false;
    text("conclusion", result.interpretation.headline);
    text("interpretation", result.interpretation.message);
    text("alpha-message", result.interpretation.alpha_message);
    text("scope-warning", result.interpretation.scope);
    text("inference-warning", result.interpretation.warning);
    text("mean-gross", percent(result.statistics["ARL.Mean.gross"]));
    text("mean-net", percent(result.statistics["ARL.Mean.primary"]));
    text("month-count", result.monthly.length);
    text("statistics", JSON.stringify({
        statistics: result.statistics, factor_status: result.factor_status
    }, null, 2));
    $("monthly").replaceChildren(...result.monthly.map((item) => {
        const row = element("tr");
        row.append(element("td", item.month), element("td", percent(item.net_gross)), element("td", percent(item.net_primary)));
        return row;
    }));
    $("downloads").replaceChildren(...downloads.map((filename) => {
        const link = element("a", filename === "report.html" ? "Download report" : filename);
        link.href = `/api/studies/${encodeURIComponent(result.study_id)}/download/${encodeURIComponent(filename)}`;
        link.setAttribute("download", filename);
        return link;
    }));
    drawChart(result.monthly);
}

async function poll(id, epoch) {
    try {
        const row = await api(`/api/studies/${encodeURIComponent(id)}`, { signal: controller.signal });
        if (selected !== id || generation !== epoch) {
            return;
        }
        renderStudy(row);
        if (row.status === "SUCCEEDED" && resultLoaded !== id) {
            const result = await api(`/api/studies/${encodeURIComponent(id)}/results`, { signal: controller.signal });
            if (selected !== id || generation !== epoch) {
                return;
            }
            renderResult(result, row.downloads);
            resultLoaded = id;
            await history();
        }
        if (!terminal.has(row.status) && selected === id && generation === epoch) {
            timer = setTimeout(() => poll(id, epoch), 1800);
        }
    }
    catch (error) {
        if (error.name !== "AbortError" && selected === id && generation === epoch) {
            showError(error);
            timer = setTimeout(() => poll(id, epoch), 5000);
        }
    }
}

function select(id) {
    clearTimeout(timer);
    controller?.abort();
    controller = new AbortController();
    selected = id;
    generation += 1;
    resultLoaded = null;
    sessionStorage.setItem("arl.study", id);
    $("results").hidden = true;
    $("analysis").hidden = true;
    void poll(id, generation);
}
$("study-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("global-error").hidden = true;
    const file = $("paper").files[0];
    if (!file || !$("consent").checked || !ready) {
        return;
    }
    if (submitting) {
        return;
    }
    submitting = true;
    $("submit").disabled = true;
    text("submit", "Submitting…");
    try {
        const options = {
            start_month: $("start").value, end_month: $("end").value, authorize_ai_and_cloud: true
        };
        const buffer = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
        const hash = Array.from(new Uint8Array(buffer)).map((x) => x.toString(16).padStart(2, "0")).join("");
        const signature = JSON.stringify({
            options, hash, name: file.name
        });
        let saved = null;
        try {
            saved = JSON.parse(sessionStorage.getItem("arl.pending"));
        }
        catch {
        }
        if (!pending || pending.signature !== signature) {
            pending = {
                signature, key: saved?.signature === signature ? saved.key : crypto.randomUUID()
            };
        }
        sessionStorage.setItem("arl.pending", JSON.stringify(pending));
        const body = new FormData();
        body.append("paper", file);
        body.append("options", JSON.stringify(options));
        const row = await api("/api/studies", {
            method: "POST", body, headers: { "Idempotency-Key": pending.key }
        });
        pending = null;
        sessionStorage.removeItem("arl.pending");
        select(row.id);
        await history();
        $("monitor").scrollIntoView({
            behavior: "smooth", block: "start"
        });
        text("submit", "Analyze another paper & run");
    }
    catch (error) {
        showError(error);
        text("submit", "Retry saved submission");
    }
    finally {
        submitting = false;
        $("submit").disabled = !ready;
    }
});
$("check-qc").addEventListener("click", async () => {
    $("check-qc").disabled = true;
    try {
        const result = await api("/api/connections/quantconnect", { method: "POST" });
        text("connection-message", result.message);
    }
    catch (error) {
        showError(error);
    }
    finally {
        $("check-qc").disabled = false;
    }
});
$("stop").addEventListener("click", async () => {
    if (!selected || !confirm("Stop this local workflow? Existing cloud compute and in-flight model billing may continue. Stop remote compute in QuantConnect separately.")) {
        return;
    }
    try {
        await api(`/api/studies/${selected}/stop`, {
            method: "POST", body: JSON.stringify({ acknowledge_remote_may_continue: true })
        });
    }
    catch (error) {
        showError(error);
    }
});
$("resume").addEventListener("click", async () => {
    try {
        await api(`/api/studies/${selected}/resume`, { method: "POST" });
        select(selected);
    }
    catch (error) {
        showError(error);
    }
});
$("reconcile").addEventListener("click", async () => {
    const input = $("compile-id").value.trim();
    try {
        await api(`/api/studies/${selected}/reconcile`, {
            method: "POST", body: JSON.stringify(input ? { compile_id: input } : {})
        });
        select(selected);
    }
    catch (error) {
        showError(error);
    }
});
$("refresh").addEventListener("click", () => {
    void Promise.all([health(), history()]).catch(showError);
});
Promise.all([health(), history()]).then(() => {
    if (selected) {
        select(selected);
    }
}).catch(showError);
