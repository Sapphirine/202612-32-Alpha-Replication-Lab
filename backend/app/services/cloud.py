
"""Durable, single-flight QC orchestration. Never replays an uncertain create.

Only normal strategy-level results cross the provider boundary.
One dedicated remote project is created per run.
"""

from __future__ import annotations

import csv
import html
import io
import json
import math
import sqlite3
import time
import zipfile

from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from app.adapters.database import Database, insert, unpack
from app.adapters.storage import (
    atomic_write,
    canonical,
    checked_read,
    digest,
    new_id,
    now,
    sha256,
)
from app.adapters.quantconnect import QuantConnectClient, QCError
from app.config import VERSION, Settings
from app.domain.models import CloudAttachRequest
from app.domain.errors import LabError
from app.services.evidence import verify_bundle


TERMINAL = {
    'SUCCEEDED',
    'FAILED',
    'CANCELLED',
    'DETACHED',
}

WAITING = {
    'NEEDS_RECONCILIATION',
    'PAUSED',
}

ACTIVE = {
    'PREPARING',
    'UPLOADING',
    'COMPILING',
    'SUBMITTING',
    'RUNNING',
    'COLLECTING',
}

FILES = (
    'momentum_core.py',
    'research_metrics.py',
    'frozen_plan.py',
    'main.py',
)

SERIES = (
    'gross',
    'low',
    'primary',
    'high',
    'stress',
)

RESULT_STATUSES = {
    'OK',
    'INSUFFICIENT_DATA',
    'NOT_RUN_NO_FACTORS',
    'DEGENERATE_DESIGN',
    'DEGENERATE_INFERENCE',
}

DEVIATIONS = [
    'Post-publication QC sample, not the original 1965–1989 CRSP sample.',
    (
        'Provider as-of universe records are used. Vendor revisions '
        'and point-in-time eligibility are not independently certified.'
    ),
    (
        'Common/primary-share and exchange flags approximate a research '
        'universe; they are not CRSP share codes.'
    ),
    (
        'No project liquidity-count cap or price floor is used. '
        'Positive dollar volume, common-primary-share and fundamental '
        'coverage filters remain; this is not exact CRSP universe replication.'
    ),
    (
        'Returns are QC dividend/split-adjusted close ratios, a declared '
        'provider proxy; not independently reconstructed CRSP total returns.'
    ),
    (
        'For held-position valuation only, a missing month-end close may use '
        'the latest available real adjusted close on or before the endpoint, '
        'including multi-session gaps. No future prices, synthetic source '
        'prices, or carrying across known delistings. Longer gaps create '
        'stale marks and may distort return timing, volatility and inference. '
        'Formation signals still require complete real endpoints. This is '
        'a declared valuation proxy, not an observed endpoint price or a paper rule.'
    ),
    (
        'Reference ledger is fixed-notional spread P&L, not compounded '
        'account NAV. Costs/borrow are scenarios, not calibrated historical '
        'executions.'
    ),
    (
        'If the fixed public factor download fails, factor regressions are '
        'NOT_RUN_NO_FACTORS; mean-spread inference is separate from alpha.'
    ),
    (
        'Account trading is disabled: only the research spread ledger '
        'is computed. No realistic borrowing, margin, or financing '
        'account is simulated.'
    ),
    (
        'Cloud data are not locally frozen. Source, parameters, factor '
        'hashes and remote identities are preserved; bit-identical '
        'reruns are not promised.'
    ),
    (
        'No security-level exports, Object Store downloads, market-data '
        'logs, or alpha certification. The automated evidence check '
        'is not human review.'
    ),
]


def account_binding(settings: Settings) -> str:
    return digest({
        'user_id': settings.qc_user_id,
        'organization_id': settings.qc_organization_id,
    })


def _event(
    conn: sqlite3.Connection,
    run_id: str,
    event_type: str,
    payload: dict,
) -> None:
    seq = conn.execute(
        'SELECT COALESCE(MAX(seq),0)+1 FROM qc_events WHERE run_id=?',
        (run_id,),
    ).fetchone()[0]

    insert(
        conn,
        'qc_events',
        {
            'run_id': run_id,
            'seq': seq,
            'event_type': event_type,
            'payload_json': canonical(payload).decode(),
            'created_at': now(),
        },
    )


class CloudResearch:

    def __init__(
        self,
        settings: Settings,
        db: Database,
        client: QuantConnectClient | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.db = db
        self.client = client or QuantConnectClient(settings)
        self.clock = clock

    def get(self, table: str, identity: str) -> dict[str, Any]:
        if table not in {'qc_runs', 'qc_experiments'}:
            raise ValueError('Internal table only')

        with self.db.connection() as conn:
            row = conn.execute(
                f'SELECT * FROM {table} WHERE id=?',
                (identity,),
            ).fetchone()

        if row is None:
            raise LabError(
                'NOT_FOUND',
                'Cloud object not found.',
                404,
            )

        return unpack(row)

    def list(self, table: str) -> list[dict]:
        if table not in {'qc_runs', 'qc_experiments'}:
            raise ValueError('Internal table only')

        with self.db.connection() as conn:
            rows = [
                unpack(row)
                for row in conn.execute(
                    f'SELECT * FROM {table} '
                    'ORDER BY created_at DESC,id DESC LIMIT 200'
                )
            ]

        for row in rows:
            row.pop('snapshot', None)

        return rows

    def status(self) -> dict:
        return {
            'enabled': self.settings.qc_enabled,
            'configured': self.settings.qc_configured,
            'poll_seconds': self.settings.qc_poll_seconds,
            'version': VERSION,
            'credential_location': (
                'backend .env only; never send API token '
                'in chat or a browser form'
            ),
            'exports': 'Own source and aggregate strategy results only',
            'live_validation': 'NOT_RUN_BY_DISTRIBUTOR',
            'deviations': DEVIATIONS,
        }

    def check_connection(self) -> dict:
        self.client.call('authenticate')
        self.client.call('projects/read')

        return {
            'authentication': 'OK',
            'project_read': 'OK',
            'compute': 'NOT_SUBMITTED',
            'entitlements': (
                'Not proven: data and compute access require '
                'an actual cloud run.'
            ),
            'message': (
                'Authentication and project-read succeeded. '
                'No project/backtest was created.'
            ),
        }

    def freeze(self, study: dict) -> dict:
        with self.db.connection() as conn:
            existing = conn.execute(
                'SELECT id FROM qc_experiments WHERE study_id=?',
                (study['id'],),
            ).fetchone()

        if existing:
            return self.get('qc_experiments', existing[0])

        if (
            study['status'] != 'PREPARING'
            or not study['analysis_sha256']
        ):
            raise LabError(
                'AI_ANALYSIS_REQUIRED',
                'Only a verified AI analysis can enter the cloud pipeline.',
                409,
            )

        checked_read(
            self.settings.data_dir,
            study['paper_key'],
            study['paper_sha256'],
        )

        pages = json.loads(
            checked_read(
                self.settings.data_dir,
                study['pages_key'],
                study['pages_sha256'],
            )
        )['pages']

        bundle = study['analysis']

        if digest(bundle) != study['analysis_sha256']:
            raise LabError(
                'ANALYSIS_INTEGRITY',
                'Stored analysis failed its integrity check.',
            )

        verify_bundle(bundle, pages)

        if digest(study['policy']) != study['policy_sha256']:
            raise LabError(
                'POLICY_INTEGRITY',
                'Frozen research policy changed.',
            )

        plan = dict(study['policy']['plan'])
        rules = bundle['analysis']['rules']

        plan.update({
            key: rules[key]
            for key in (
                'formation_months',
                'holding_months',
                'gap_months',
                'quantiles',
            )
        })

        plan['warmup_formation_start'] = str(
            pd.Period(plan['start_month'], 'M') - 6
        )

        plan['collection_buffer_end'] = str(
            (
                (pd.Period(plan['end_month'], 'M') + 1).start_time
                + pd.Timedelta(days=7)
            ).date()
        )

        factor_state = study['factor'] or {
            'status': 'UNAVAILABLE',
            'rows': {},
        }

        factors = factor_state['rows']

        if factors and digest(factors) != factor_state['sha256']:
            raise LabError(
                'FACTOR_INTEGRITY',
                'Frozen factor snapshot changed.',
            )

        factor_manifest = (
            {
                key: value
                for key, value in factor_state.items()
                if key != 'rows'
            }
            if factors
            else None
        )

        sources = dict(study['policy']['source_files'])
        binding = account_binding(self.settings)

        if binding != study['policy']['account_binding']:
            raise LabError(
                'QC_ACCOUNT_CHANGED',
                'The configured account differs from the submitted study.',
                409,
            )

        fingerprint = digest({
            'plan': plan,
            'analysis': study['analysis_sha256'],
            'paper': study['paper_sha256'],
            'factor': factor_manifest,
            'sources': sources,
            'account_binding': binding,
        })

        sources['frozen_plan.py'] = (
            'import json\n'
            + 'PLAN = json.loads('
            + repr(canonical(plan).decode())
            + ')\n'
            + 'FACTORS = json.loads('
            + repr(canonical(factors).decode())
            + ')\n'
            + 'FINGERPRINT = '
            + repr(fingerprint)
            + '\n'
        )

        snapshot = {
            'schema_version': 'ai-only-v1',
            'plan': plan,
            'analysis': bundle,
            'analysis_sha256': study['analysis_sha256'],
            'paper_sha256': study['paper_sha256'],
            'factor': factor_manifest,
            'factor_status': factor_state['status'],
            'source_files': sources,
            'source_hashes': {
                name: sha256(source.encode())
                for name, source in sources.items()
            },
            'fingerprint': fingerprint,
            'account_binding': binding,
            'created_with': VERSION,
            'market_data_snapshot': (
                'NOT_EXPORTED_NOT_LOCALLY_FROZEN'
            ),
        }

        identity = new_id('qexp')

        with self.db.connection(write=True) as conn:
            existing = conn.execute(
                'SELECT id FROM qc_experiments WHERE study_id=?',
                (study['id'],),
            ).fetchone()

            if existing:
                return self.get('qc_experiments', existing[0])

            insert(
                conn,
                'qc_experiments',
                {
                    'id': identity,
                    'study_id': study['id'],
                    'plan_json': canonical(plan).decode(),
                    'plan_sha256': digest(plan),
                    'snapshot_json': canonical(snapshot).decode(),
                    'snapshot_sha256': digest(snapshot),
                    'account_binding': binding,
                    'created_at': now(),
                },
            )

        return self.get('qc_experiments', identity)

    def _validate(self, experiment: dict) -> None:
        if (
            digest(experiment['plan']) != experiment['plan_sha256']
            or digest(experiment['snapshot'])
            != experiment['snapshot_sha256']
        ):
            raise LabError(
                'CLOUD_SNAPSHOT_INTEGRITY',
                'Frozen cloud snapshot failed verification.',
            )

        if experiment['account_binding'] != account_binding(self.settings):
            raise LabError(
                'QC_ACCOUNT_CHANGED',
                (
                    'Configured QC user/organization differs from the '
                    'frozen experiment. Restore it or freeze a new experiment.'
                ),
                409,
            )

        snapshot = experiment['snapshot']

        if (
            snapshot['plan'] != experiment['plan']
            or snapshot['account_binding']
            != experiment['account_binding']
        ):
            raise LabError(
                'CLOUD_SNAPSHOT_INTEGRITY',
                'Frozen plan/account inconsistency.',
            )

        if (
            set(snapshot['source_files']) != set(FILES)
            or set(snapshot['source_hashes']) != set(FILES)
        ):
            raise LabError(
                'CLOUD_SOURCE_INTEGRITY',
                'Frozen cloud source bundle is incomplete.',
            )

        for name, source in snapshot['source_files'].items():
            if (
                name not in FILES
                or sha256(source.encode())
                != snapshot['source_hashes'][name]
            ):
                raise LabError(
                    'CLOUD_SOURCE_INTEGRITY',
                    'Cloud source integrity mismatch.',
                )

    def submit(self, experiment_id, key):
        if not 8 <= len(key) <= 160:
            raise LabError(
                'IDEMPOTENCY_KEY',
                'Use an idempotency key of 8–160 characters.',
            )

        with self.db.connection() as conn:
            old = conn.execute(
                'SELECT * FROM qc_runs WHERE idempotency_key=?',
                (key,),
            ).fetchone()

        if old:
            if old['experiment_id'] != experiment_id:
                raise LabError(
                    'IDEMPOTENCY_CONFLICT',
                    'Key already belongs to another experiment.',
                    409,
                )

            return unpack(old)

        experiment = self.get('qc_experiments', experiment_id)
        self._validate(experiment)

        if (
            not self.settings.qc_enabled
            or not self.settings.qc_configured
        ):
            raise LabError(
                'QC_NOT_CONFIGURED',
                (
                    'Enable/configure QC locally and restart '
                    'before cloud submission.'
                ),
                409,
            )

        identity = new_id('qrun')
        stamp = now()

        with self.db.connection(write=True) as conn:
            old = conn.execute(
                'SELECT * FROM qc_runs WHERE idempotency_key=?',
                (key,),
            ).fetchone()

            if old:
                if old['experiment_id'] != experiment_id:
                    raise LabError(
                        'IDEMPOTENCY_CONFLICT',
                        'Repeated key targets another experiment.',
                        409,
                    )

                return unpack(old)

            insert(
                conn,
                'qc_runs',
                {
                    'id': identity,
                    'experiment_id': experiment_id,
                    'idempotency_key': key,
                    'status': 'QUEUED',
                    'stage': 'CREATE_PROJECT',
                    'remote_name': 'ARL-AI-' + identity,
                    'created_at': stamp,
                    'updated_at': stamp,
                },
            )

            _event(
                conn,
                identity,
                'QUEUED',
                {
                    'message': (
                        'Explicit cloud compute consent recorded. '
                        'Dedicated project will be created; no auto purchase.'
                    )
                },
            )

        return self.get('qc_runs', identity)

    def events(self, run_id):
        self.get('qc_runs', run_id)

        with self.db.connection() as conn:
            return [
                unpack(row)
                for row in conn.execute(
                    'SELECT * FROM qc_events '
                    'WHERE run_id=? ORDER BY seq',
                    (run_id,),
                )
            ]

    def _change(
        self,
        run_id,
        fields,
        event_type=None,
        message=None,
    ):
        fields = {
            **fields,
            'updated_at': now(),
        }

        with self.db.connection(write=True) as conn:
            row = conn.execute(
                'SELECT status FROM qc_runs WHERE id=?',
                (run_id,),
            ).fetchone()

            if row is None or row['status'] in TERMINAL:
                return

            conn.execute(
                'UPDATE qc_runs SET '
                + ','.join(key + '=?' for key in fields)
                + ' WHERE id=?',
                (*fields.values(), run_id),
            )

            if event_type:
                _event(
                    conn,
                    run_id,
                    event_type,
                    {'message': message or event_type},
                )

    def recover(self):
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT id FROM qc_runs "
                "WHERE request_inflight IS NOT NULL "
                "AND status NOT IN "
                "('SUCCEEDED','FAILED','CANCELLED','DETACHED')"
            ).fetchall()

        for row in rows:
            self._change(
                row['id'],
                {
                    'status': 'NEEDS_RECONCILIATION',
                    'error_code': 'QC_UNKNOWN_WRITE',
                    'error_message': (
                        'Worker restarted with an unacknowledged remote '
                        'write. Do not resubmit blindly.'
                    ),
                },
                'RECOVERY',
                (
                    'Unknown write retained for read-only reconciliation; '
                    'no remote create replay.'
                ),
            )

        return len(rows)

    def due(self):
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM qc_runs "
                "WHERE cancel_requested=1 "
                "AND status NOT IN "
                "('SUCCEEDED','FAILED','CANCELLED','DETACHED') "
                "ORDER BY created_at LIMIT 1"
            ).fetchone()

            if row:
                return unpack(row)

            rows = conn.execute(
                "SELECT * FROM qc_runs "
                "WHERE status NOT IN "
                "('QUEUED','SUCCEEDED','FAILED','CANCELLED','DETACHED') "
                "ORDER BY created_at,id"
            ).fetchall()

            if rows:
                row = rows[0]

                return (
                    unpack(row)
                    if (
                        row['status'] in ACTIVE
                        and row['poll_after'] <= self.clock()
                    )
                    else None
                )

            row = conn.execute(
                "SELECT * FROM qc_runs "
                "WHERE status='QUEUED' "
                "ORDER BY created_at,id LIMIT 1"
            ).fetchone()

            return unpack(row) if row else None

    def _wait(self, row, **fields):
        self._change(
            row['id'],
            {
                'poll_after': (
                    self.clock()
                    + self.settings.qc_poll_seconds
                ),
                'failures': 0,
                **fields,
            },
        )

    def _write(self, row, operation, endpoint, payload, apply):
        self._change(
            row['id'],
            {
                'status': 'SUBMITTING',
                'request_inflight': operation,
                'resume_status': row['status'],
            },
            'WRITE_INTENT',
            operation,
        )

        data = self.client.call(endpoint, payload)
        fields = apply(data)

        self._change(
            row['id'],
            {
                'request_inflight': None,
                'resume_status': None,
                'failures': 0,
                'poll_after': 0,
                **fields,
            },
            'WRITE_ACK',
            operation,
        )

    def _project(self, data, row):
        projects = data.get('projects')

        if not isinstance(projects, list):
            raise ValueError('Missing project list')

        matches = [
            project
            for project in projects
            if (
                project.get('name') == row['remote_name']
                and project.get('organizationId')
                == self.settings.qc_organization_id
            )
        ]

        if (
            len(matches) != 1
            or not isinstance(matches[0].get('projectId'), int)
            or matches[0]['projectId'] < 1
        ):
            raise ValueError('Dedicated project identity mismatch')

        return matches[0]

    def tick(self):
        row = self.due()

        if row is None:
            return None

        run_id = row['id']

        if row['cancel_requested']:
            remote_possible = bool(
                row['backtest_id']
                or row['request_inflight'] == 'create_backtest'
            )

            self._change(
                run_id,
                {
                    'status': (
                        'DETACHED'
                        if remote_possible
                        else 'CANCELLED'
                    ),
                    'finished_at': now(),
                },
                'TRACKING_STOPPED',
                (
                    'Remote compute may continue. Stop the exact '
                    'backtest in QC Resources; no destructive node '
                    'API was called.'
                ),
            )

            return run_id

        try:
            exp = self.get(
                'qc_experiments',
                row['experiment_id'],
            )

            self._validate(exp)

            if row['status'] == 'QUEUED':
                self._change(
                    run_id,
                    {'status': 'PREPARING'},
                    'PREPARING',
                    'Creating a dedicated cloud project.',
                )

                row = self.get('qc_runs', run_id)

            self._advance(row, exp)

        except QCError as exc:
            current = self.get('qc_runs', run_id)

            if exc.ambiguous:
                self._change(
                    run_id,
                    {
                        'status': 'NEEDS_RECONCILIATION',
                        'error_code': exc.code,
                        'error_message': exc.message,
                    },
                    'NEEDS_RECONCILIATION',
                    exc.message,
                )

            elif (
                exc.retryable
                and not current['request_inflight']
            ):
                failures = current['failures'] + 1

                if failures >= 5:
                    self._change(
                        run_id,
                        {
                            'status': 'PAUSED',
                            'resume_status': current['status'],
                            'failures': failures,
                            'error_code': exc.code,
                            'error_message': exc.message,
                        },
                        'PAUSED',
                        (
                            'Five safe-read failures. Resume explicitly; '
                            'remote compute may continue.'
                        ),
                    )

                else:
                    self._change(
                        run_id,
                        {
                            'failures': failures,
                            'poll_after': (
                                self.clock()
                                + min(300, 5 * 2 ** failures)
                            ),
                            'error_code': exc.code,
                            'error_message': exc.message,
                        },
                        'READ_RETRY',
                        (
                            'Bounded backoff; '
                            'no create request is repeated.'
                        ),
                    )

            elif (
                not current['request_inflight']
                and current['project_id']
            ):
                self._change(
                    run_id,
                    {
                        'status': 'PAUSED',
                        'resume_status': current['status'],
                        'error_code': exc.code,
                        'error_message': exc.message,
                    },
                    'PAUSED',
                    exc.message,
                )

            else:
                self._change(
                    run_id,
                    {
                        'status': 'FAILED',
                        'finished_at': now(),
                        'request_inflight': None,
                        'error_code': exc.code,
                        'error_message': exc.message,
                    },
                    'FAILED',
                    exc.message,
                )

        except (LabError, ValueError, KeyError, TypeError) as exc:
            current = self.get('qc_runs', run_id)
            ambiguous = bool(current['request_inflight'])

            code = (
                exc.code
                if isinstance(exc, LabError)
                else 'QC_CONTRACT_MISMATCH'
            )

            message = (
                exc.message
                if isinstance(exc, LabError)
                else (
                    'Unexpected provider contract. Inspect the remote '
                    'project; no raw provider response was exported.'
                )
            )

            self._change(
                run_id,
                {
                    'status': (
                        'NEEDS_RECONCILIATION'
                        if ambiguous
                        else 'FAILED'
                    ),
                    'finished_at': None if ambiguous else now(),
                    'error_code': code,
                    'error_message': message,
                },
                (
                    'NEEDS_RECONCILIATION'
                    if ambiguous
                    else 'FAILED'
                ),
                message,
            )

        except Exception:
            current = self.get('qc_runs', run_id)
            unknown = bool(current['request_inflight'])

            self._change(
                run_id,
                {
                    'status': (
                        'NEEDS_RECONCILIATION'
                        if unknown
                        else 'PAUSED'
                    ),
                    'resume_status': (
                        current['resume_status']
                        or current['status']
                    ),
                    'error_code': 'QC_INTERNAL_ERROR',
                    'error_message': (
                        'Unexpected orchestration error. '
                        'No automatic mutation replay.'
                    ),
                },
                'PAUSED',
                (
                    'Inspect tests/local diagnostics; '
                    'remote job may continue.'
                ),
            )

        return run_id

    def _advance(self, row: dict, exp: dict) -> None:
        run_id = row['id']
        pid = row['project_id']
        snapshot = exp['snapshot']

        if row['status'] == 'PREPARING':

            def accept(data):
                project = self._project(data, row)

                meta = {
                    key: project[key]
                    for key in [
                        'projectId',
                        'organizationId',
                        'name',
                        'leanVersionId',
                        'leanPinnedToMaster',
                    ]
                    if key in project
                }

                return {
                    'status': 'UPLOADING',
                    'stage': 'UPLOAD_SOURCE',
                    'project_id': project['projectId'],
                    'provider_json': canonical(meta).decode(),
                }

            self._write(
                row,
                'create_project',
                'projects/create',
                {
                    'name': row['remote_name'],
                    'language': 'Py',
                    'organizationId': (
                        self.settings.qc_organization_id
                    ),
                },
                accept,
            )

        elif row['status'] == 'UPLOADING':
            index = row['upload_index']

            if index >= len(FILES):
                self._write(
                    row,
                    'create_compile',
                    'compile/create',
                    {'projectId': pid},
                    lambda data: {
                        'status': 'COMPILING',
                        'stage': 'WAIT_COMPILE',
                        'compile_id': self._identifier(
                            data['compileId']
                        ),
                    },
                )

                return

            name = FILES[index]
            content = snapshot['source_files'][name]

            data = self.client.call(
                'files/read',
                {'projectId': pid},
            )

            files = data.get('files', [])

            existing = next(
                (
                    file
                    for file in files
                    if file.get('name') == name
                ),
                None,
            )

            if existing and existing.get('content') == content:
                self._change(
                    run_id,
                    {'upload_index': index + 1},
                )

                return

            endpoint = (
                'files/update'
                if existing
                else 'files/create'
            )

            self._write(
                row,
                'upload:' + name,
                endpoint,
                {
                    'projectId': pid,
                    'name': name,
                    'content': content,
                },
                lambda data: {
                    'status': 'UPLOADING',
                    'upload_index': index + 1,
                },
            )

        elif row['status'] == 'COMPILING':
            data = self.client.call(
                'compile/read',
                {
                    'projectId': pid,
                    'compileId': row['compile_id'],
                },
            )

            if data.get('state') == 'BuildError':
                raise LabError(
                    'QC_BUILD_ERROR',
                    (
                        'QC compilation failed. Inspect compiler '
                        'diagnostics in the dedicated QC project; '
                        'no backtest was submitted.'
                    ),
                )

            if data.get('state') == 'InQueue':
                self._wait(row)
                return

            if data.get('state') != 'BuildSuccess':
                raise ValueError('Unknown compile state')

            data = self.client.call(
                'files/read',
                {'projectId': pid},
            )

            remote = {
                file.get('name'): file.get('content')
                for file in data.get('files', [])
            }

            if any(
                remote.get(name) != source
                for name, source
                in snapshot['source_files'].items()
            ):
                raise LabError(
                    'QC_SOURCE_CHANGED',
                    (
                        'Remote source differs from frozen bundle. '
                        'Do not edit the dedicated project mid-run.'
                    ),
                )

            self._write(
                row,
                'create_backtest',
                'backtests/create',
                {
                    'projectId': pid,
                    'compileId': row['compile_id'],
                    'backtestName': row['remote_name'],
                    'parameters': {
                        'arl_fingerprint': snapshot['fingerprint'],
                    },
                },
                lambda data: {
                    'status': 'RUNNING',
                    'stage': 'WAIT_BACKTEST',
                    'backtest_id': self._backtest_identity(
                        data['backtest'],
                        row,
                    ),
                    'poll_after': (
                        self.clock()
                        + self.settings.qc_poll_seconds
                    ),
                },
            )

        elif row['status'] == 'RUNNING':
            data = self.client.call(
                'backtests/read',
                {
                    'projectId': pid,
                    'backtestId': row['backtest_id'],
                },
            )

            backtest = data['backtest']

            self._backtest_identity(
                backtest,
                row,
                known=True,
            )

            if (
                backtest.get('error')
                or backtest.get('hasInitializeError')
                or backtest.get('status') == 'Runtime Error'
            ):
                raise LabError(
                    'QC_BACKTEST_ERROR',
                    self._runtime_error_message(backtest, row),
                )

            progress = float(backtest.get('progress', 0))

            if (
                not math.isfinite(progress)
                or not 0 <= progress <= 1
            ):
                raise ValueError('Invalid progress')

            if backtest.get('completed') is not True:
                self._wait(row, progress=progress)
                return

            runtime = self._runtime(
                backtest.get('runtimeStatistics', {}),
                snapshot,
                parameter_set=backtest.get('parameterSet'),
            )

            meta = {
                **row['provider'],
                'runtime': runtime,
                'backtest_status': 'COMPLETED',
                'account_statistics': self._account_statistics(
                    backtest.get('statistics', {})
                ),
                'remote_snapshot_id': (
                    backtest.get('snapshotId')
                    if isinstance(backtest.get('snapshotId'), int)
                    else None
                ),
            }

            self._change(
                run_id,
                {
                    'status': 'COLLECTING',
                    'stage': 'READ_AGGREGATE_CHART',
                    'provider_json': canonical(meta).decode(),
                    'progress': 1.0,
                    'poll_after': 0,
                },
                'COLLECTING',
                (
                    'Backtest completed. Collecting only '
                    'strategy-level portfolio curves.'
                ),
            )

        elif row['status'] == 'COLLECTING':
            plan = exp['plan']
            zone = ZoneInfo('America/New_York')

            start = datetime.fromisoformat(
                plan['start_month'] + '-01'
            ).replace(tzinfo=zone).timestamp()

            end = datetime.fromisoformat(
                plan['collection_buffer_end']
            ).replace(tzinfo=zone).timestamp()

            data = self.client.call(
                'backtests/chart/read',
                {
                    'projectId': pid,
                    'backtestId': row['backtest_id'],
                    'name': 'ARL Monthly',
                    'count': 1000,
                    'start': int(start),
                    'end': int(end),
                },
            )

            if data.get('status') == 'loading':
                self._wait(row)
                return

            monthly = self._chart(data['chart'], plan)

            self._publish(row, exp, monthly)

        elif row['status'] == 'SUBMITTING':
            self._change(
                run_id,
                {'status': 'NEEDS_RECONCILIATION'},
                'NEEDS_RECONCILIATION',
                (
                    'Unacknowledged write must be '
                    'reconciled, not replayed.'
                ),
            )

    @staticmethod
    def _runtime_error_message(backtest, row):
        import re

        text = html.unescape(
            str(backtest.get('error') or '')
        )

        text += '\n' + html.unescape(
            str(backtest.get('stacktrace') or '')
        )

        known = {
            'UNSUPPORTED_EXECUTION_POLICY',
            'UNSUPPORTED_EXTRACTED_RULES',
            'UNSUPPORTED_HELD_PRICE_POLICY',
            'INVALID_REAL_DAILY_PRICE',
            'HELD_MONTH_ENDPOINT_MISSING',
            'ENDPOINT_CALENDAR_MISSING',
            'HELD_PRICE_GAP_EXCEEDS_ONE_SESSION',
            'HELD_PRIOR_PRICE_UNAVAILABLE',
            'FINGERPRINT_PARAMETER_MISMATCH',
            'FORWARD_LOOKING_PRICE_REJECTED',
            'HELD_DELISTING_REQUIRES_REVIEW',
            'DELISTING_CHECK_UNAVAILABLE',
            'CALENDAR_ENDPOINT_MISSING',
            'INVALID_HELD_PRICE',
            'INCOMPLETE_COHORT_WARMUP',
            'SIGNAL_CALENDAR_MISSING',
            'INSUFFICIENT_ELIGIBLE_UNIVERSE',
            'INCOMPLETE_EVALUATION',
            'INVALID_MONTH',
            'UNSETTLED_MONTH',
            'NONCONSECUTIVE_MONTH',
            'INVALID_SETTLEMENT_MONTH',
            'HELD_RETURN_MISSING',
            'INVALID_RF',
            'INVALID_HELD_RETURN',
            'NONFINITE_REGRESSION_INPUT',
            'FACTOR_MONTH_MISSING',
        }

        markers = list(dict.fromkeys(
            word
            for word in re.findall(
                r'\b[A-Z][A-Z0-9_]+\b',
                text,
            )
            if word in known
        ))

        detail = (
            ', '.join(markers)
            if markers
            else 'Unclassified provider error'
        )

        if 'INSUFFICIENT_ELIGIBLE_UNIVERSE' in markers:
            counts = re.findall(
                r'\b(fundamentals|candidates|nonempty_histories|'
                r'complete_scores|minimum)=(\d{1,9})\b',
                text,
            )

            if counts:
                detail += '; ' + ', '.join(
                    f'{key}={value}'
                    for key, value in dict(counts).items()
                )

        phase = (
            'initialization'
            if backtest.get('hasInitializeError')
            else 'execution'
        )

        return (
            f'QuantConnect {phase} failed: {detail}. '
            f'Project ID: {row["project_id"]}; '
            f'backtest ID: {row["backtest_id"]}. '
            'Inspect the original error through QC for full details; '
            'no partial study is certified.'
        )

    @staticmethod
    def _identifier(value):
        import re

        if (
            not isinstance(value, str)
            or not re.fullmatch(
                '[A-Za-z0-9_-]{1,200}',
                value,
            )
        ):
            raise ValueError('Invalid provider ID')

        return value

    def _backtest_identity(self, backtest, row, known=False):
        identity = self._identifier(
            backtest['backtestId']
        )

        if known and identity != row['backtest_id']:
            raise ValueError('Wrong backtest ID')

        if (
            backtest.get('projectId') != row['project_id']
            or backtest.get('name') != row['remote_name']
        ):
            raise ValueError('Backtest project/name mismatch')

        if backtest.get(
            'organizationId',
            self.settings.qc_organization_id,
        ) != self.settings.qc_organization_id:
            raise ValueError('Wrong backtest organization')

        return identity

    def _runtime(
        self,
        raw: dict,
        snapshot: dict,
        parameter_set: dict | None = None,
    ) -> dict:
        if not isinstance(raw, dict):
            raise ValueError('Invalid runtime statistics')

        if parameter_set is not None and not isinstance(
            parameter_set, dict
        ):
            raise ValueError('Invalid parameter set')

        expected = snapshot['fingerprint']

        runtime_fingerprint = raw.get('ARL.Fingerprint')

        parameter_fingerprint = (
            parameter_set or {}
        ).get('arl_fingerprint')

        if (
            (
                runtime_fingerprint is not None
                and runtime_fingerprint != expected
            )
            or (
                parameter_fingerprint is not None
                and parameter_fingerprint != expected
            )
            or (
                runtime_fingerprint != expected
                and parameter_fingerprint != expected
            )
        ):
            raise LabError(
                'QC_FINGERPRINT_MISMATCH',
                (
                    'No matching returned fingerprint '
                    'or conflicting run identity.'
                ),
            )

        if str(raw.get('ARL.Complete', '')).lower() != 'true':
            raise LabError(
                'QC_RESEARCH_NOT_COMPLETE',
                'Research completion marker missing.',
            )

        if raw.get('ARL.Protocol') != 'qc-monthly-v0.4':
            raise ValueError('Wrong protocol')

        n = len(
            pd.period_range(
                snapshot['plan']['start_month'],
                snapshot['plan']['end_month'],
                freq='M',
            )
        )

        numeric = [
            'ARL.Months',
            'ARL.Terminals',
            'ARL.UniverseMin',
            'ARL.MeanTurnover',
            'ARL.AccountInvalidOrders',
        ]

        numeric += [
            'ARL.Mean.' + label
            for label in SERIES
        ]

        out = {}

        for key in numeric:
            value = float(raw[key])

            if not math.isfinite(value):
                raise ValueError('Nonfinite statistic')

            out[key] = value

        if (
            out['ARL.Months'] != n
            or out['ARL.UniverseMin'] < 30
        ):
            raise ValueError('Incomplete period/universe')

        prefixes = [
            'MeanTest',
            'FF3',
            'FF3_MOM',
        ] + [
            'HAC' + str(lag)
            for lag
            in snapshot['plan']['hac']['sensitivity_lags']
        ]

        for prefix in prefixes:
            key = 'ARL.' + prefix + '.Status'

            if (
                (
                    snapshot['factor'] is not None
                    or prefix == 'MeanTest'
                )
                and key not in raw
            ):
                raise ValueError(
                    'Factor snapshot exists but regression status is absent'
                )

            status = raw.get(
                key,
                'NOT_RUN_NO_FACTORS',
            )

            if (
                (
                    snapshot['factor'] is not None
                    or prefix == 'MeanTest'
                )
                and status == 'NOT_RUN_NO_FACTORS'
            ):
                raise ValueError(
                    'Factor snapshot was not used'
                )

            if status not in RESULT_STATUSES:
                raise ValueError(
                    'Unknown inference status'
                )

            out[key] = status

            if status == 'OK':
                if (
                    n < snapshot['plan']['minimum_inference_months']
                    or (
                        prefix != 'MeanTest'
                        and snapshot['factor'] is None
                    )
                ):
                    raise ValueError('Invalid inference gate')

                for suffix in [
                    'alpha',
                    'se',
                    'p',
                    'lo',
                    'hi',
                ]:
                    statistic_key = (
                        'ARL.' + prefix + '.' + suffix
                    )

                    value = float(raw[statistic_key])

                    if not math.isfinite(value):
                        raise ValueError('Nonfinite inference')

                    out[statistic_key] = value

                if (
                    not 0 <= out['ARL.' + prefix + '.p'] <= 1
                    or out['ARL.' + prefix + '.se'] <= 0
                ):
                    raise ValueError(
                        'Invalid inference statistic'
                    )

        expected_policy = snapshot['plan'].get(
            'held_price_policy',
            'halt',
        )

        policy = raw.get(
            'ARL.HeldPricePolicy',
            'halt',
        )

        if policy in {
            'previous_session',
            'last_observed_close',
        }:
            count = float(raw['ARL.FilledEndpoints'])

        else:
            count = float(
                raw.get('ARL.FilledEndpoints', 0)
            )

        if (
            policy != expected_policy
            or policy not in {
                'halt',
                'previous_session',
                'last_observed_close',
            }
        ):
            raise ValueError('Held-price policy mismatch')

        if (
            not math.isfinite(count)
            or count < 0
            or not count.is_integer()
        ):
            raise ValueError(
                'Invalid filled-endpoint count'
            )

        if policy == 'halt' and count != 0:
            raise ValueError(
                'Strict policy cannot use carried prices'
            )

        out['ARL.HeldPricePolicy'] = policy
        out['ARL.FilledEndpoints'] = int(count)

        out['ARL.Fingerprint'] = expected

        out['ARL.FingerprintSource'] = (
            'runtime_statistics'
            if runtime_fingerprint == expected
            else 'backtest_parameter_set'
        )

        out['ARL.Complete'] = True

        return out

    @staticmethod
    def _account_statistics(raw):
        import re

        allowed = {
            'Total Orders',
            'Total Fees',
            'Net Profit',
            'Compounding Annual Return',
            'Drawdown',
            'Sharpe Ratio',
        }

        return {
            key: str(value)
            for key, value in raw.items()
            if (
                key in allowed
                and re.fullmatch(
                    '[-+0-9.,%$ eE]{1,100}',
                    str(value),
                )
            )
        }

    @staticmethod
    def _chart(chart, plan):
        if (
            chart.get('name') != 'ARL Monthly'
            or not isinstance(chart.get('series'), dict)
        ):
            raise ValueError('Unexpected chart')

        expected = pd.period_range(
            plan['start_month'],
            plan['end_month'],
            freq='M',
        ).astype(str).tolist()

        rows = {
            month: {'month': month}
            for month in expected
        }

        for name in SERIES:
            series = chart['series'].get(name)

            if not isinstance(series, dict):
                raise LabError(
                    'QC_CURVE_MISSING',
                    (
                        'A required portfolio series is missing; '
                        'no filling/interpolation is allowed.'
                    ),
                )

            seen = set()

            for point in series.get('values', []):
                if isinstance(point, dict):
                    x, y = point['x'], point['y']

                elif (
                    isinstance(point, list)
                    and len(point) == 2
                ):
                    x, y = point

                else:
                    raise ValueError(
                        'Unexpected chart point format'
                    )

                x, y = float(x), float(y)

                if (
                    not math.isfinite(x)
                    or not math.isfinite(y)
                ):
                    raise ValueError('Nonfinite chart point')

                stamp = datetime.fromtimestamp(
                    x,
                    ZoneInfo('America/New_York'),
                )

                month = str(
                    pd.Period(
                        stamp.strftime('%Y-%m'),
                        'M',
                    ) - 1
                )

                if month not in rows or month in seen:
                    raise ValueError(
                        'Unexpected/duplicate strategy observation'
                    )

                seen.add(month)

                rows[month]['net_' + name] = y

            if seen != set(expected):
                raise LabError(
                    'QC_CURVE_INCOMPLETE',
                    (
                        'Chart lacks exact monthly observations '
                        '(possibly sampled). No interpolation or '
                        'silent month dropping.'
                    ),
                )

        return [
            rows[month]
            for month in expected
        ]

    def _publish(self, row, exp, monthly):
        runtime = row['provider']['runtime']
        plan = exp['plan']

        for label in SERIES:
            calculated_mean = sum(
                item['net_' + label]
                for item in monthly
            ) / len(monthly)

            if not math.isclose(
                calculated_mean,
                runtime['ARL.Mean.' + label],
                abs_tol=1e-09,
                rel_tol=1e-07,
            ):
                raise LabError(
                    'QC_SUMMARY_MISMATCH',
                    (
                        'Portfolio curve does not agree with '
                        'cloud aggregate; do not infer results '
                        'from sampled curves.'
                    ),
                )

        result = {
            'schema_version': 'ai-only-v1',
            'execution_backend': 'quantconnect_cloud',
            'run_id': row['id'],
            'fingerprint': exp['snapshot']['fingerprint'],
            'plan': plan,
            'remote': {
                key: row[key]
                for key in [
                    'project_id',
                    'compile_id',
                    'backtest_id',
                    'remote_name',
                ]
            },
            'provider_identity': {
                key: value
                for key, value in row['provider'].items()
                if key not in {
                    'runtime',
                    'account_statistics',
                }
            },
            'evidence_label': (
                'ENGINEERING_SMOKE_ONLY'
                if plan['purpose'] == 'connection_smoke'
                else 'INCONCLUSIVE'
            ),
            'historical_replication': 'NOT_RUN',
            'monthly': monthly,
            'statistics': runtime,
            'account_statistics': (
                row['provider']['account_statistics']
                if plan['account_simulation']
                else {}
            ),
            'account_notice': (
                'Provider account statistics include the simulated '
                'calendar including warmup/buffer and use different '
                'timing/scaling. QC default fee models, not the research '
                'cost scenario. No financing/borrow-availability model; '
                'not paper spread alpha.'
            ),
            'limitations': plan.get('deviations', DEVIATIONS),
            'source': (
                'QC API reported completion; '
                'security-level inputs were NOT exported.'
            ),
            'data_capability_review': 'NOT_INDEPENDENTLY_VERIFIED',
            'retrieved_at': now(),
        }

        output = io.StringIO(newline='')

        writer = csv.DictWriter(
            output,
            fieldnames=[
                'month',
                *['net_' + label for label in SERIES],
            ],
        )

        writer.writeheader()
        writer.writerows(monthly)

        report = self._report(result)

        exports = {
            'metrics.json': canonical(result),
            'snapshot.json': canonical(exp['snapshot']),
            'portfolio_monthly.csv': (
                output.getvalue().encode()
            ),
            'report.html': report,
            'source_bundle.zip': self.bundle(exp['id']),
        }

        artifacts = {}

        for filename, content in exports.items():
            key = f"cloud/{row['id']}/{filename}"

            atomic_write(
                self.settings.data_dir,
                key,
                content,
            )

            artifacts[filename] = {
                'key': key,
                'sha256': sha256(content),
                'bytes': len(content),
            }

        with self.db.connection(write=True) as conn:
            current = conn.execute(
                'SELECT cancel_requested,status '
                'FROM qc_runs WHERE id=?',
                (row['id'],),
            ).fetchone()

            if current['cancel_requested']:
                conn.execute(
                    "UPDATE qc_runs "
                    "SET status='DETACHED',"
                    "finished_at=?,updated_at=? WHERE id=?",
                    (
                        now(),
                        now(),
                        row['id'],
                    ),
                )

                _event(
                    conn,
                    row['id'],
                    'TRACKING_STOPPED',
                    {
                        'message': (
                            'Cancelled before publication. '
                            'Remote job was not deleted.'
                        )
                    },
                )

                return

            meta = {
                **row['provider'],
                'artifacts': artifacts,
            }

            conn.execute(
                "UPDATE qc_runs "
                "SET status='SUCCEEDED',stage='COMPLETE',"
                "result_key=?,result_sha256=?,provider_json=?,"
                "finished_at=?,updated_at=?,"
                "error_code=NULL,error_message=NULL WHERE id=?",
                (
                    artifacts['metrics.json']['key'],
                    artifacts['metrics.json']['sha256'],
                    canonical(meta).decode(),
                    now(),
                    now(),
                    row['id'],
                ),
            )

            _event(
                conn,
                row['id'],
                'SUCCEEDED',
                {
                    'message': (
                        'Five aggregate/own-source artifacts '
                        'published. Original sample was not run.'
                    )
                },
            )

    @staticmethod
    def _report(result):
        e = lambda value: html.escape(
            str(value),
            quote=True,
        )

        rows = ''.join(
            '<tr><td>'
            + e(item['month'])
            + '</td><td>'
            + e(f"{item['net_gross']:.6%}")
            + '</td><td>'
            + e(f"{item['net_primary']:.6%}")
            + '</td></tr>'
            for item in result['monthly']
        )

        return (
            '<!doctype html>'
            '<html lang=\'en\'>'
            '<meta charset=\'utf-8\'>'
            '<meta http-equiv=\'Content-Security-Policy\' '
            'content="default-src \'none\'; '
            'style-src \'unsafe-inline\'">'
            '<title>Alpha Replication Lab — QC research</title>'
            '<style>'
            'body{font:16px system-ui;max-width:1000px;'
            'margin:40px auto;padding:20px}'
            'td,th{padding:7px;border-bottom:1px solid #ddd}'
            'pre{white-space:pre-wrap;overflow-wrap:anywhere}'
            '.warning{padding:18px;background:#fff2d8}'
            '</style>'
            '<h1>QC real-data retest</h1>'
            '<div class="warning">'
            + e(result['evidence_label'])
            + ' · Original-sample replication: NOT_RUN. '
            'Fixed-notional spread, not CAGR.</div>'
            '<h2>Run identity and provenance</h2><pre>'
            + e(json.dumps(
                {
                    key: result[key]
                    for key in [
                        'run_id',
                        'fingerprint',
                        'remote',
                        'provider_identity',
                        'data_capability_review',
                    ]
                },
                indent=2,
            ))
            + '</pre><h2>Frozen plan</h2><pre>'
            + e(json.dumps(result['plan'], indent=2))
            + '</pre><h2>Cloud aggregate statistics</h2><pre>'
            + e(json.dumps(result['statistics'], indent=2))
            + '</pre><h2>Monthly portfolio performance</h2>'
            '<table><tr><th>Month</th>'
            '<th>Gross</th><th>Primary net</th></tr>'
            + rows
            + '</table>'
            '<h2>Optional account illustration (separate)</h2><p>'
            + e(result['account_notice'])
            + '</p><pre>'
            + e(json.dumps(
                result['account_statistics'],
                indent=2,
            ))
            + '</pre><h2>Limitations</h2>'
            + ''.join(
                '<p>' + e(item) + '</p>'
                for item in result['limitations']
            )
            + '</html>'
        ).encode()

    def bundle(self, experiment_id: str) -> bytes:
        exp = self.get(
            'qc_experiments',
            experiment_id,
        )

        if digest(exp['snapshot']) != exp['snapshot_sha256']:
            raise LabError(
                'CLOUD_SNAPSHOT_INTEGRITY',
                'Snapshot changed.',
            )

        out = io.BytesIO()

        with zipfile.ZipFile(
            out,
            'w',
            zipfile.ZIP_DEFLATED,
        ) as archive:
            for name in FILES:
                entry = zipfile.ZipInfo(
                    name,
                    (2026, 1, 1, 0, 0, 0),
                )

                entry.compress_type = zipfile.ZIP_DEFLATED

                archive.writestr(
                    entry,
                    exp['snapshot']['source_files'][name],
                )

        return out.getvalue()

    def view_result(
        self,
        run_id: str,
        kind: str = 'view',
    ) -> dict:
        row = self.get('qc_runs', run_id)

        if row['status'] != 'SUCCEEDED':
            raise LabError(
                'QC_NOT_COMPLETE',
                'Cloud result is not completely published.',
                409,
            )

        raw = checked_read(
            self.settings.data_dir,
            row['result_key'],
            row['result_sha256'],
        )

        self._access(run_id, kind)

        return json.loads(raw)

    def _access(self, run_id, kind):
        with self.db.connection(write=True) as conn:
            insert(
                conn,
                'qc_accesses',
                {
                    'id': new_id('qaccess'),
                    'run_id': run_id,
                    'action': kind,
                    'created_at': now(),
                },
            )

    def download(
        self,
        run_id: str,
        filename: str,
    ) -> bytes:
        row = self.get('qc_runs', run_id)

        if row['status'] != 'SUCCEEDED':
            raise LabError(
                'QC_NOT_COMPLETE',
                'No partial artifact downloads.',
                409,
            )

        item = row['provider'].get(
            'artifacts',
            {},
        ).get(filename)

        if item is None:
            raise LabError(
                'NOT_FOUND',
                'No such cloud artifact.',
                404,
            )

        raw = checked_read(
            self.settings.data_dir,
            item['key'],
            item['sha256'],
        )

        self._access(
            run_id,
            'download:' + filename,
        )

        return raw

    def detach(self, run_id: str) -> dict:
        row = self.get('qc_runs', run_id)

        if row['status'] in TERMINAL:
            return row

        self._change(
            run_id,
            {'cancel_requested': 1},
            'CANCEL_REQUESTED',
            (
                'Stop local progression/tracking. '
                'This is NOT a remote-node stop; '
                'check QC Resources for running work.'
            ),
        )

        return self.get('qc_runs', run_id)

    def resume(self, run_id: str) -> dict:
        row = self.get('qc_runs', run_id)

        if row['status'] != 'PAUSED':
            raise LabError(
                'QC_NOT_PAUSED',
                (
                    'Only paused safe-read jobs can resume. '
                    'Unknown writes require reconciliation.'
                ),
                409,
            )

        self._validate(
            self.get(
                'qc_experiments',
                row['experiment_id'],
            )
        )

        stage = row['resume_status']

        if (
            stage not in ACTIVE
            or stage == 'SUBMITTING'
            or row['request_inflight']
        ):
            raise LabError(
                'QC_UNCERTAIN_WRITE',
                'Resolve the unknown write explicitly.',
                409,
            )

        self._change(
            run_id,
            {
                'status': stage,
                'resume_status': None,
                'poll_after': 0,
                'failures': 0,
                'error_code': None,
                'error_message': None,
            },
            'RESUMED',
            'Resume safe reads; not a new backtest.',
        )

        return self.get('qc_runs', run_id)

    def reconcile(
        self,
        run_id,
        request: CloudAttachRequest,
    ):
        row = self.get('qc_runs', run_id)

        if row['status'] != 'NEEDS_RECONCILIATION':
            raise LabError(
                'QC_NOT_UNCERTAIN',
                'Only uncertain writes can be reconciled.',
                409,
            )

        exp = self.get(
            'qc_experiments',
            row['experiment_id'],
        )

        self._validate(exp)

        operation = row['request_inflight']
        fields = {}

        if operation == 'create_project':
            payload = (
                {'projectId': request.project_id}
                if request.project_id
                else {}
            )

            project = self._project(
                self.client.call(
                    'projects/read',
                    payload,
                ),
                row,
            )

            fields = {
                'project_id': project['projectId'],
                'status': 'UPLOADING',
                'provider_json': canonical({
                    key: project[key]
                    for key in [
                        'projectId',
                        'organizationId',
                        'name',
                        'leanVersionId',
                        'leanPinnedToMaster',
                    ]
                    if key in project
                }).decode(),
            }

        elif operation and operation.startswith('upload:'):
            name = operation.split(':', 1)[1]

            data = self.client.call(
                'files/read',
                {
                    'projectId': row['project_id'],
                },
            )

            exact = any(
                file.get('name') == name
                and file.get('content')
                == exp['snapshot']['source_files'][name]
                for file in data.get('files', [])
            )

            fields = {
                'status': 'UPLOADING',
                'upload_index': (
                    row['upload_index'] + int(exact)
                ),
            }

        elif operation == 'create_compile':
            if not request.compile_id:
                raise LabError(
                    'QC_COMPILE_ID_REQUIRED',
                    (
                        'Provide the compile ID from QC. '
                        'No automatic second compile/create is sent.'
                    ),
                    409,
                )

            data = self.client.call(
                'compile/read',
                {
                    'projectId': row['project_id'],
                    'compileId': request.compile_id,
                },
            )

            if data.get('compileId') != request.compile_id:
                raise ValueError(
                    'Compile identity mismatch'
                )

            fields = {
                'status': 'COMPILING',
                'compile_id': request.compile_id,
            }

        elif operation == 'create_backtest':
            if request.backtest_id:
                data = self.client.call(
                    'backtests/read',
                    {
                        'projectId': row['project_id'],
                        'backtestId': request.backtest_id,
                    },
                )

                candidates = [
                    data['backtest'],
                ]

            else:
                data = self.client.call(
                    'backtests/list',
                    {
                        'projectId': row['project_id'],
                    },
                )

                candidates = [
                    candidate
                    for candidate in data.get('backtests', [])
                    if candidate.get('name')
                    == row['remote_name']
                ]

            if len(candidates) != 1:
                raise LabError(
                    'QC_RECONCILE_NOT_UNIQUE',
                    (
                        'No unique remote run found. '
                        'Wait or provide its exact ID; '
                        'do not blindly resubmit.'
                    ),
                    409,
                )

            identity = self._backtest_identity(
                candidates[0],
                row,
            )

            fields = {
                'status': 'RUNNING',
                'backtest_id': identity,
            }

        else:
            raise LabError(
                'QC_RECONCILIATION_UNSUPPORTED',
                (
                    'Inspect the cloud project and stop tracking '
                    'explicitly; automatic replay is disabled.'
                ),
                409,
            )

        self._change(
            run_id,
            {
                **fields,
                'request_inflight': None,
                'resume_status': None,
                'poll_after': 0,
                'failures': 0,
                'error_code': None,
                'error_message': None,
            },
            'RECONCILED',
            (
                'Matched remote identity/source '
                'using read-only requests.'
            ),
        )

        return self.get('qc_runs', run_id)
