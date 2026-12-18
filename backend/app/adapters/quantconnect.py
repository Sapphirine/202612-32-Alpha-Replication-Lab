"""Small fixed-origin QC v2 transport. No SDK, trading endpoints, raw-data APIs, or HTTP replay.

Network/5xx failures of mutating calls are ambiguous. The orchestration service must
persist intent BEFORE calling. This adapter never retries a cloud mutation.
"""
from __future__ import annotations
import base64
import hashlib
import json
import time
import httpx
from app.domain.errors import LabError
BASE_URL = 'https://www.quantconnect.com/api/v2/'
ALLOWED = {
    'authenticate',
    'projects/create',
    'projects/read',
    'files/read',
    'files/create',
    'files/update',
    'compile/create',
    'compile/read',
    'backtests/create',
    'backtests/read',
    'backtests/list',
    'backtests/chart/read',
    'projects/nodes/read'
}
READ_ONLY = {
    'authenticate',
    'projects/read',
    'files/read',
    'compile/read',
    'backtests/read',
    'backtests/list',
    'backtests/chart/read',
    'projects/nodes/read'
}


class QCError(LabError):

    def __init__(self, code, message, *, ambiguous=False, retryable=False):
        super().__init__(code, message, 502)
        self.ambiguous, self.retryable = (ambiguous, retryable)


class QuantConnectClient:

    def __init__(self, settings, *, transport=None, clock=time.time):
        self.settings, self.transport, self.clock = (settings, transport, clock)

    def headers(self):
        timestamp = str(int(self.clock()))
        signature = hashlib.sha256(f'{self.settings.qc_api_token}:{timestamp}'.encode()).hexdigest()
        auth = base64.b64encode(f'{self.settings.qc_user_id}:{signature}'.encode()).decode()
        return {
            'Authorization': 'Basic ' + auth,
            'Timestamp': timestamp,
            'Content-Type': 'application/json'
        }

    def call(self, endpoint: str, payload: dict | None=None) -> dict:
        if endpoint not in ALLOWED:
            raise LabError(
                'QC_ENDPOINT_BLOCKED',
                'This release exposes only approved backtest-management endpoints.',
                403
            )
        if not self.settings.qc_enabled or not self.settings.qc_configured:
            raise LabError(
                'QC_NOT_CONFIGURED',
                'Set QC_ENABLE_CLOUD=true and credentials in the local backend .env, then restart.',
                409
            )
        mutation = endpoint not in READ_ONLY
        try:
            with httpx.Client(
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport
            ) as client:
                with client.stream(
                    'POST',
                    BASE_URL + endpoint,
                    headers=self.headers(),
                    json=payload or {}
                ) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise QCError(
                            'QC_REDIRECT_BLOCKED',
                            'QC redirected the request; no redirect was followed.',
                            ambiguous=mutation
                        )
                    if status in (401, 403):
                        raise QCError(
                            'QC_ACCESS_DENIED',
                            'QC denied access. Check token, clock, organization and API entitlement in QC.'
                        )
                    if status == 429:
                        raise QCError(
                            'QC_RATE_LIMIT',
                            'QC rate limit. Safe reads may be retried; creates require reconciliation.',
                            ambiguous=mutation,
                            retryable=not mutation
                        )
                    if status >= 500:
                        raise QCError(
                            'QC_PROVIDER_UNAVAILABLE',
                            'QC server error. Mutation outcome may be unknown.',
                            ambiguous=mutation,
                            retryable=not mutation
                        )
                    if status >= 400:
                        raise QCError(
                            'QC_REQUEST_REJECTED',
                            'QC rejected the request. Inspect the dedicated project in QC; response content is not exported.'
                        )
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        content.extend(chunk)
                        if len(content) > 8 * 1024 * 1024:
                            raise QCError(
                                'QC_RESPONSE_LIMIT',
                                'Response exceeded the bounded reader.',
                                ambiguous=mutation
                            )
            data = json.loads(content)
            if not isinstance(data, dict) or not isinstance(data.get('success'), bool):
                raise ValueError('Invalid QC response envelope')
        except (httpx.HTTPError, ValueError, UnicodeError) as exc:
            raise QCError(
                'QC_TRANSPORT_ERROR',
                'QC transport/JSON failure; no automatic write replay.',
                ambiguous=mutation,
                retryable=not mutation
            ) from None
        if data.get('success') is not True:
            raise QCError(
                'QC_OPERATION_REJECTED',
                'QC reported success=false. Check access/resources or compilation in the QC website.'
            )
        return data
