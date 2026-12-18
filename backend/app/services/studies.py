"""The only product workflow: uploaded PDF -> AI evidence -> cloud research -> report."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.adapters.database import Database, insert, unpack
from app.adapters.factors import FactorSource
from app.adapters.llm import PaperAI
from app.adapters.storage import atomic_write, canonical, checked_read, digest, new_id, now, sha256
from app.config import ROOT, VERSION, Settings
from app.domain.errors import Cancelled, LabError
from app.domain.models import PaperAnalysis, StudyRequest, Verification
from app.services.cloud import DEVIATIONS, CloudResearch, account_binding
from app.services.evidence import validate_extraction, validate_verification, verify_bundle

logger = logging.getLogger(__name__)
TERMINAL = frozenset({"SUCCEEDED", "BLOCKED", "FAILED", "INTERRUPTED", "CANCELLED", "DETACHED"})
BLOCKING_CODES = frozenset({
    "UNSUPPORTED_PAPER", "PAPER_IDENTITY_MISMATCH", "PAPER_IDENTITY_EVIDENCE",
    "UNRESOLVED_PAPER_RULES", "UNSUPPORTED_PAPER_RULES", "INVALID_CITATION",
    "CITATION_NOT_FOUND", "INCOMPLETE_EVIDENCE", "INCOMPLETE_AI_VERIFICATION",
    "AI_VERIFICATION_REJECTED", "AI_REFUSED", "AI_SCHEMA_MISMATCH",
})


def policy_snapshot(settings: Settings, request: StudyRequest) -> dict:
    plan = {
        **request.model_dump(exclude={"authorize_ai_and_cloud"}),
        "execution_backend": "quantconnect_cloud", "protocol": "qc-monthly-v0.4",
        "purpose": "subsequent_sample", "universe": "NYSE_AMEX_common",
        "universe_cap": 0, "minimum_price": 0.0, "minimum_eligible_assets": 30,
        "primary_cost_bps": 10.0, "annual_borrow_bps": 300.0,
        "terminal_policy": "halt", "account_simulation": False,
        "held_price_policy": "last_observed_close", "hac": {"maxlags": 6, "sensitivity_lags": [3, 12]},
        "minimum_inference_months": 60,
        "return_definition": "qc_adjusted_close_ratio_proxy",
        "historical_replication": "NOT_RUN", "accounting_basis": "fixed_reference_notional",
        "deviations": DEVIATIONS,
    }
    return {
        "version": VERSION, "plan": plan, "account_binding": account_binding(settings),
        "extraction_model": settings.openai_model,
        "verification_model": settings.openai_verifier_model or settings.openai_model,
        "factor_download_enabled": settings.factor_download_enabled,
        "source_files": {
            name: (ROOT / "quantconnect" / name).read_text()
            for name in ("main.py", "momentum_core.py", "research_metrics.py")
        },
        "consent": "User explicitly authorized two model calls, public factor retrieval/upload, and one automatic cloud study.",
    }


def add_event(conn, identity: str, event_type: str, message: str) -> None:
    seq = conn.execute(
        "SELECT COALESCE(MAX(seq),0)+1 FROM study_events WHERE study_id=?", (identity,)
    ).fetchone()[0]
    insert(conn, "study_events", {
        "study_id": identity, "seq": seq, "event_type": event_type,
        "message": message, "created_at": now(),
    })


class Studies:
    def __init__(self, settings: Settings, db: Database, cloud: CloudResearch | None = None):
        self.settings = settings
        self.db = db
        self.cloud = cloud or CloudResearch(settings, db)

    def create(self, request: StudyRequest, content: bytes, filename: str, key: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,160}", key):
            raise LabError(
                "IDEMPOTENCY_KEY",
                "Use a request ID of 8-160 safe ASCII characters.",
                400,
            )
        name = filename.replace("\\", "/").split("/")[-1][:180]
        if not name.lower().endswith(".pdf") or not content.startswith(b"%PDF-"):
            raise LabError(
                "PDF_REQUIRED",
                "Upload a text PDF. Templates and demo inputs are not supported.",
            )
        if not 100 <= len(content) <= self.settings.max_pdf_bytes:
            raise LabError("PDF_SIZE", "PDF size must be between 100 bytes and 10 MiB.", 413)
        request_hash = digest({
            "request": request.model_dump(),
            "paper": sha256(content),
            "name": name,
        })
        with self.db.connection() as conn:
            old = conn.execute("SELECT * FROM studies WHERE request_key=?", (key,)).fetchone()
        if old:
            if old["request_sha256"] != request_hash:
                raise LabError(
                    "IDEMPOTENCY_CONFLICT",
                    "This request ID belongs to different inputs.",
                    409,
                )
            return self.public(unpack(old))
        if not self.settings.ready:
            raise LabError(
                "PROVIDERS_NOT_CONFIGURED",
                "Configure both the model provider and QuantConnect in .env, then restart. AI extraction cannot be skipped.",
                409,
            )
        policy = policy_snapshot(self.settings, request)
        identity = new_id("study")
        paper_key = f"studies/{identity}/paper.pdf"
        atomic_write(self.settings.data_dir, paper_key, content)
        stamp = now()
        with self.db.connection(write=True) as conn:
            old = conn.execute("SELECT * FROM studies WHERE request_key=?", (key,)).fetchone()
            if old:
                if old["request_sha256"] != request_hash:
                    raise LabError(
                        "IDEMPOTENCY_CONFLICT",
                        "Request ID already exists with different inputs.",
                        409,
                    )
                return self.public(unpack(old))
            insert(conn, "studies", {
                "id": identity, "request_key": key, "request_sha256": request_hash,
                "paper_name": name, "paper_key": paper_key, "paper_sha256": sha256(content),
                "request_json": canonical(request.model_dump()).decode(),
                "policy_json": canonical(policy).decode(), "policy_sha256": digest(policy),
                "status": "QUEUED", "created_at": stamp, "updated_at": stamp,
            })
            add_event(
                conn,
                identity,
                "QUEUED",
                "PDF queued. Two mandatory AI passes precede any cloud submission.",
            )
        return self.detail(identity)

    def public(self, study: dict) -> dict:
        result = {key: study[key] for key in (
            "id", "paper_name", "paper_sha256", "status", "created_at", "updated_at",
            "finished_at", "error_code", "error_message", "cancel_requested",
        )}
        result["request"] = study["request"]
        result["analysis"] = study["analysis"]
        result["factor_status"] = (
            {key: value for key, value in study["factor"].items() if key not in {"rows", "sources"}}
            if study["factor"] else None
        )
        result["cloud"] = None
        if study["cloud_run_id"]:
            cloud = self.cloud.get("qc_runs", study["cloud_run_id"])
            result["cloud"] = {key: cloud[key] for key in (
                "id", "status", "stage", "progress", "project_id", "compile_id", "backtest_id",
                "error_code", "error_message", "request_inflight",
            )}
            if study["status"] == "CLOUD":
                result["display_status"] = cloud["status"]
        result.setdefault("display_status", study["status"])
        result["downloads"] = sorted(study["artifacts"]) if study["status"] == "SUCCEEDED" else []
        return result

    def detail(self, identity: str) -> dict:
        study = self.db.study(identity)
        if study["analysis_sha256"] and digest(study["analysis"]) != study["analysis_sha256"]:
            raise LabError("ANALYSIS_INTEGRITY", "Verified analysis changed on disk.")
        result = self.public(study)
        with self.db.connection() as conn:
            result["events"] = [dict(row) for row in conn.execute(
                "SELECT seq,event_type,message,created_at FROM study_events WHERE study_id=? ORDER BY seq", (identity,)
            )]
        if study["cloud_run_id"]:
            result["cloud_events"] = self.cloud.events(study["cloud_run_id"])
        return result

    def list(self) -> list[dict]:
        with self.db.connection() as conn:
            rows = [unpack(row) for row in conn.execute("SELECT * FROM studies ORDER BY created_at DESC LIMIT 50")]
        output = []
        for row in rows:
            item = self.public(row)
            item.pop("analysis", None)
            output.append(item)
        return output

    def change(self, identity: str, fields: dict, message: str | None = None) -> None:
        allowed = {
            "status", "inflight", "pages_key", "pages_sha256", "extraction_json", "extraction_sha256",
            "analysis_json", "analysis_sha256", "factor_json", "cloud_run_id", "cancel_requested",
            "artifacts_json", "error_code", "error_message", "finished_at",
        }
        if not fields.keys() <= allowed:
            raise ValueError("Invalid internal study update")
        with self.db.connection(write=True) as conn:
            current = conn.execute("SELECT status FROM studies WHERE id=?", (identity,)).fetchone()
            if current is None or current["status"] in TERMINAL:
                return
            values = {**fields, "updated_at": now()}
            conn.execute(
                "UPDATE studies SET " + ",".join(f"{key}=?" for key in values) + " WHERE id=?",
                (*values.values(), identity),
            )
            if message:
                add_event(conn, identity, fields.get("status", current["status"]), message)

    def stop(self, identity: str) -> dict:
        self.db.study(identity)
        self.change(
            identity,
            {"cancel_requested": 1},
            "Stop requested. In-flight model calls may be billed; remote compute is not cancelled.",
        )
        return self.detail(identity)

    def result(self, identity: str) -> dict:
        return json.loads(self.download(identity, "metrics.json"))

    def download(self, identity: str, filename: str) -> bytes:
        row = self.db.study(identity)
        if row["status"] != "SUCCEEDED":
            raise LabError("STUDY_NOT_COMPLETE", "No completed report is available.", 409)
        artifact = row["artifacts"].get(filename)
        if artifact is None:
            raise LabError("NOT_FOUND", "Artifact not found.", 404)
        return checked_read(self.settings.data_dir, artifact["key"], artifact["sha256"])


class StudyPipeline:
    def __init__(
        self, studies: Studies, ai: PaperAI | None = None,
        factors: FactorSource | None = None,
    ):
        self.studies = studies
        self.settings = studies.settings
        self.db = studies.db
        self.cloud = studies.cloud
        self.ai = ai or PaperAI(self.settings)
        self.factors = factors or FactorSource(self.settings)

    def recover(self) -> None:
        self.cloud.recover()
        with self.db.connection() as conn:
            rows = conn.execute("SELECT id FROM studies WHERE inflight IS NOT NULL AND status NOT IN ('SUCCEEDED','BLOCKED','FAILED','INTERRUPTED','CANCELLED','DETACHED')").fetchall()
        for row in rows:
            self.studies.change(row["id"], {
                "status": "INTERRUPTED", "inflight": None, "finished_at": now(),
                "error_code": "AI_CALL_INTERRUPTED",
                "error_message": "An AI call was in progress at shutdown. It may have been billed and is not replayed automatically. Inspect the receipt, then explicitly start a new study.",
            }, "Interrupted model request retained; no automatic paid retry.")

    def _check_cancel(self, identity: str) -> None:
        if self.db.study(identity)["cancel_requested"]:
            raise Cancelled()

    def _pages(self, row: dict) -> list[dict]:
        checked_read(self.settings.data_dir, row["paper_key"], row["paper_sha256"])
        return json.loads(checked_read(
            self.settings.data_dir,
            row["pages_key"],
            row["pages_sha256"],
        ))["pages"]

    def _call_ai(
        self,
        row: dict,
        phase: str,
        pages: list[dict],
        candidate: dict | None = None,
    ) -> dict:
        policy = row["policy"]
        actual = self.settings.openai_model if phase == "extract" else (self.settings.openai_verifier_model or self.settings.openai_model)
        expected = policy["extraction_model" if phase == "extract" else "verification_model"]
        if actual != expected:
            raise LabError(
                "MODEL_CONFIGURATION_CHANGED",
                "Restore the submitted model configuration or start a new study.",
            )
        self.studies.change(
            row["id"],
            {"inflight": phase},
            f"Calling the {phase} model once; automatic retries are disabled.",
        )
        result = self.ai.request(phase, pages, candidate)
        atomic_write(
            self.settings.data_dir,
            f"studies/{row['id']}/ai-{phase}.json",
            canonical(result),
        )
        self._check_cancel(row["id"])
        return result

    def tick(self) -> str | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM studies WHERE status NOT IN ('SUCCEEDED','BLOCKED','FAILED','INTERRUPTED','CANCELLED','DETACHED') ORDER BY created_at,id LIMIT 1").fetchone()
        if row is None:
            return None
        row = unpack(row)
        identity = row["id"]
        try:
            self._check_cancel(identity)
            if digest(row["policy"]) != row["policy_sha256"]:
                raise LabError("POLICY_INTEGRITY", "Stored research policy changed.")
            self._advance(row)
        except Cancelled:
            current = self.db.study(identity)
            detached = False
            if current["cloud_run_id"]:
                self.cloud.detach(current["cloud_run_id"])
                self.cloud.tick()
                remote = self.cloud.get("qc_runs", current["cloud_run_id"])
                detached = bool(remote["backtest_id"] or remote["request_inflight"] == "create_backtest")
            self.studies.change(identity, {
                "status": "DETACHED" if detached else "CANCELLED", "inflight": None,
                "finished_at": now(),
            }, "Local workflow stopped. This is not a cancellation of remote compute or in-flight model billing.")
        except LabError as exc:
            status = "BLOCKED" if exc.code in BLOCKING_CODES else "FAILED"
            self.studies.change(identity, {
                "status": status, "inflight": None, "finished_at": now(),
                "error_code": exc.code, "error_message": exc.message,
            }, exc.message)
        except Exception:
            logger.exception("Study failed: %s", identity)
            self.studies.change(identity, {
                "status": "FAILED", "inflight": None, "finished_at": now(),
                "error_code": "INTERNAL_ERROR", "error_message": "Unexpected internal error. Inspect the local worker log; no automatic paid retry.",
            }, "Unexpected pipeline error; no automatic replay.")
        return identity

    def _advance(self, row: dict) -> None:
        identity = row["id"]
        if row["status"] == "QUEUED":
            self.studies.change(
                identity,
                {"status": "PARSING"},
                "Reading the uploaded PDF text layer.",
            )
        elif row["status"] == "PARSING":
            checked_read(self.settings.data_dir, row["paper_key"], row["paper_sha256"])
            try:
                completed = subprocess.run(
                    [sys.executable, str(ROOT / "backend/app/adapters/pdf_parser.py"),
                     str(self.settings.data_dir / row["paper_key"])],
                    capture_output=True, text=True, timeout=25, check=False,
                )
                parsed = json.loads(completed.stdout)
                if completed.returncode or not parsed.get("ok"):
                    raise LabError(
                        "PDF_TEXT_UNAVAILABLE",
                        "No usable text PDF, or the parsing safety limits were exceeded. Scanned/OCR and encrypted PDFs are not supported.",
                    )
            except subprocess.TimeoutExpired:
                raise LabError("PDF_TIMEOUT", "PDF parsing exceeded its time limit.") from None
            except (ValueError, OSError):
                raise LabError("PDF_PARSE_FAILED", "The bounded PDF parser failed.") from None
            self._check_cancel(identity)
            key = f"studies/{identity}/pages.json"
            data = canonical(parsed)
            atomic_write(self.settings.data_dir, key, data)
            self.studies.change(
                identity,
                {"pages_key": key, "pages_sha256": sha256(data), "status": "EXTRACTING"},
                "PDF parsed. Starting mandatory source-grounded AI analysis.",
            )
        elif row["status"] == "EXTRACTING":
            pages = self._pages(row)
            response = self._call_ai(row, "extract", pages)
            candidate = self.ai.parse("extract", response)
            assert isinstance(candidate, PaperAnalysis)
            validate_extraction(candidate, pages)
            extraction = {"analysis": candidate.model_dump(), "receipt": response["receipt"]}
            self.studies.change(identity, {
                "extraction_json": canonical(extraction).decode(), "extraction_sha256": digest(extraction),
                "inflight": None, "status": "VERIFYING",
            }, "Extraction and exact page quotations passed structural checks. Auditing semantic support.")
        elif row["status"] == "VERIFYING":
            pages = self._pages(row)
            if digest(row["extraction"]) != row["extraction_sha256"]:
                raise LabError(
                    "EXTRACTION_INTEGRITY",
                    "Stored extraction changed before verification.",
                )
            candidate = PaperAnalysis.model_validate(row["extraction"]["analysis"])
            validate_extraction(candidate, pages)
            response = self._call_ai(row, "verify", pages, candidate.model_dump())
            verification = self.ai.parse("verify", response)
            assert isinstance(verification, Verification)
            validate_verification(verification)
            bundle = {
                "analysis": candidate.model_dump(), "verification": verification.model_dump(),
                "source_text_sha256": digest(pages), "paper_sha256": row["paper_sha256"],
                "receipts": {
                    "extract": row["extraction"]["receipt"],
                    "verify": response["receipt"],
                },
                "review_kind": "AUTOMATED_TWO_PASS_NOT_HUMAN_REVIEW",
            }
            verify_bundle(bundle, pages)
            self.studies.change(identity, {"analysis_json": canonical(bundle).decode(),
                "analysis_sha256": digest(bundle), "inflight": None, "status": "PREPARING"},
                "Both AI passes completed. This is automated verification, not proof of semantic correctness.")
        elif row["status"] == "PREPARING":
            verify_bundle(row["analysis"], self._pages(row))
            if row["factor"] is None:
                if row["policy"]["factor_download_enabled"]:
                    factor = self.factors.fetch(
                        identity,
                        row["request"]["start_month"],
                        row["request"]["end_month"],
                    )
                else:
                    factor = FactorSource.unavailable("Disabled in the submitted policy.")
                self._check_cancel(identity)
                self.studies.change(identity, {"factor_json": canonical(factor).decode()},
                    "Factor snapshot: " + factor["status"] + ". No synthetic substitute is permitted.")
                return
            exp = self.cloud.freeze(row)
            self._check_cancel(identity)
            run = self.cloud.submit(exp["id"], "study:" + identity)
            self.studies.change(
                identity,
                {"cloud_run_id": run["id"], "status": "CLOUD"},
                "Verified paper analysis queued for QuantConnect automatically.",
            )
        elif row["status"] == "CLOUD":
            self.cloud.tick()
            remote = self.cloud.get("qc_runs", row["cloud_run_id"])
            if remote["status"] == "SUCCEEDED":
                self.studies.change(
                    identity,
                    {"status": "REPORTING"},
                    "Cloud results passed integrity checks. Preparing the research report.",
                )
            elif remote["status"] in {"FAILED", "CANCELLED", "DETACHED"}:
                self.studies.change(identity, {
                    "status": remote["status"], "finished_at": now(),
                    "error_code": remote["error_code"], "error_message": remote["error_message"],
                }, remote["error_message"] or "Cloud task stopped; no completed research conclusion.")
        elif row["status"] == "REPORTING":
            from app.services.reporting import build_report, summarize
            verify_bundle(row["analysis"], self._pages(row))
            result = self.cloud.view_result(row["cloud_run_id"])
            result["study_id"] = identity
            result["paper_analysis"] = row["analysis"]
            result["factor_status"] = {key: value for key, value in row["factor"].items() if key not in {"rows", "sources"}}
            result["interpretation"] = summarize(result)
            files = {
                "metrics.json": canonical(result), "paper_analysis.json": canonical(row["analysis"]),
                "report.html": build_report(result),
            }
            for filename in ("portfolio_monthly.csv", "snapshot.json", "source_bundle.zip"):
                files[filename] = self.cloud.download(row["cloud_run_id"], filename)
            artifacts = {}
            for filename, content in files.items():
                self._check_cancel(identity)
                key = f"studies/{identity}/results/{filename}"
                atomic_write(self.settings.data_dir, key, content)
                artifacts[filename] = {"key": key, "sha256": sha256(content), "bytes": len(content)}
            # Publication and final cancellation check share one database transaction.
            with self.db.connection(write=True) as conn:
                current = conn.execute(
                    "SELECT cancel_requested FROM studies WHERE id=?",
                    (identity,),
                ).fetchone()
                if current["cancel_requested"]:
                    raise Cancelled()
                conn.execute("UPDATE studies SET artifacts_json=?,status='SUCCEEDED',updated_at=?,finished_at=? WHERE id=?",
                    (canonical(artifacts).decode(), now(), now(), identity))
                add_event(
                    conn,
                    identity,
                    "SUCCEEDED",
                    "Completed research report published. Original historical-sample replication remains NOT_RUN.",
                )
