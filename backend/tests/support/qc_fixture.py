"""OFFLINE HTTP CONTRACT FIXTURE. Not a QC server and NOT market data.

Only imported by tests/explicit offline verification scripts. Production has no
mock/live toggle and never substitutes this fixture for a real provider failure.
"""
import ast
import json
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx
import pandas as pd


class Clock:

    def __init__(self):
        self.value = 1800000000.0

    def __call__(self):
        return self.value

    def advance(self, n=1000):
        self.value += n


class OfflineQC:

    def __init__(self, organization='test-org'):
        self.organization = organization
        self.calls = []
        self.projects = {}
        self.files = {}
        self.compiles = {}
        self.backtests = {}
        self.fail_after = {}
        self.fail_before = {}
        self.fail_read = 0
        self.chart_loading = 0
        self.leak_probe = 'DO_NOT_EXPORT_PROVIDER_SECURITY_DATA'

    def _inputs(self, pid):
        tree = ast.parse(self.files[pid]['frozen_plan.py'])
        out = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                key = node.targets[0].id
                if key in ('PLAN', 'FACTORS'):
                    out[key] = json.loads(ast.literal_eval(node.value.args[0]))
                elif key == 'FINGERPRINT':
                    out[key] = ast.literal_eval(node.value)
        return out

    def result(self, pid, bid, name):
        inputs = self._inputs(pid)
        plan = inputs['PLAN']
        months = pd.period_range(
            plan['start_month'],
            plan['end_month'],
            freq='M'
        ).astype(str).tolist()
        rows = []
        for i, m in enumerate(months):
            gross = 0.006 + i % 5 * 0.0008
            row = {'month': m}
            for label, cost, borrow in [
                ('gross', 0, 0),
                ('low', 5, 300),
                ('primary', plan['primary_cost_bps'], plan['annual_borrow_bps']),
                ('high', 25, 300),
                ('stress', 25, 500)
            ]:
                row['net_' + label] = gross - 1.2 * cost / 10000 - 0.8 * borrow / 10000 / 12
            rows.append(row)
        runtime = {
            'ARL.Complete': 'true',
            'ARL.Protocol': 'qc-monthly-v0.4',
            'ARL.Months': str(len(rows)),
            'ARL.Terminals': '0',
            'ARL.UniverseMin': '60',
            'ARL.MeanTurnover': '1.2',
            'ARL.AccountInvalidOrders': '0',
            'ARL.HeldPricePolicy': plan.get(
                'held_price_policy', 'halt'
            ),
            'ARL.FilledEndpoints': '0',
            'ARL.FF3.Status': 'NOT_RUN_NO_FACTORS',
            'ARL.FF3_MOM.Status': 'NOT_RUN_NO_FACTORS',
            'ARL.MeanTest.Status': 'INSUFFICIENT_DATA',
            'UnapprovedRawData': self.leak_probe
        }
        from research_metrics import aggregate_statistics
        ledger = [{
            **row,
            'terminal_count': 0,
            'eligible_count': 60,
            'traded_notional': 1.2
        } for row in rows]
        calculated = aggregate_statistics(ledger, inputs['FACTORS'], plan)
        runtime.update({key: str(value) for key, value in calculated.items()})
        series = {}
        for label in ['gross', 'low', 'primary', 'high', 'stress']:
            runtime['ARL.Mean.' + label] = str(sum((r['net_' + label] for r in rows)) / len(rows))
            series[label] = {
                'name': label,
                'values': [{
                    'x': int(datetime.fromisoformat(str(pd.Period(r['month'], 'M') + 1) + '-02T07:00:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp()),
                    'y': r['net_' + label]
                } for r in rows]
            }
        series['SECRET SECURITY PRICES'] = {'values': [[0, 123.456]]}
        result = {
            'projectId': pid,
            'backtestId': bid,
            'organizationId': self.organization,
            'name': name,
            'completed': True,
            'progress': 1,
            'status': 'Completed.',
            'error': None,
            'runtimeStatistics': runtime,
            'statistics': {
                'Total Orders': '25',
                'Net Profit': '1.25%',
                'Leaked Security': self.leak_probe
            },
            'snapshotId': 20261210,
            'rawVendorData': self.leak_probe
        }
        return (result, {'name': 'ARL Monthly', 'series': series})

    def handler(self, request):
        endpoint = request.url.path.replace('/api/v2/', '')
        payload = json.loads(request.content or b'{}')
        self.calls.append((endpoint, payload, dict(request.headers)))
        assert request.url.host == 'www.quantconnect.com'
        assert 'authorization' in request.headers and 'timestamp' in request.headers
        if endpoint in self.fail_before:
            value = self.fail_before.pop(endpoint)
            if isinstance(value, int):
                return httpx.Response(
                    value,
                    json={'success': False, 'errors': ['PRIVATE DETAIL ' + self.leak_probe]}
                )
            raise httpx.ReadTimeout('Fixture timeout containing SECRET_TOKEN', request=request)
        if endpoint == 'backtests/read' and self.fail_read:
            self.fail_read -= 1
            return httpx.Response(503, json={'success': False})
        if endpoint == 'authenticate':
            data = {'success': True}
        elif endpoint == 'projects/read':
            projects = list(self.projects.values())
            if payload.get('projectId'):
                projects = [p for p in projects if p['projectId'] == payload['projectId']]
            data = {'success': True, 'projects': projects}
        elif endpoint == 'projects/create':
            pid = 100 + len(self.projects)
            project = {
                'projectId': pid,
                'organizationId': payload['organizationId'],
                'name': payload['name'],
                'leanVersionId': 12345,
                'leanPinnedToMaster': False
            }
            self.projects[pid] = project
            self.files[pid] = {'main.py': '# default QC project'}
            data = {'success': True, 'projects': [project]}
        elif endpoint == 'files/read':
            data = {
                'success': True,
                'files': [
                    {'name': n, 'content': c} for n,
                    c in self.files[payload['projectId']].items() if not payload.get('name') or payload['name'] == n
                ]
            }
        elif endpoint in ('files/create', 'files/update'):
            self.files[payload['projectId']][payload['name']] = payload['content']
            data = {'success': True}
        elif endpoint == 'compile/create':
            cid = f'compile_{len(self.compiles) + 1}'
            self.compiles[cid] = {'projectId': payload['projectId'], 'state': 'BuildSuccess'}
            data = {'success': True, 'compileId': cid}
        elif endpoint == 'compile/read':
            cid = payload['compileId']
            data = {'success': True, 'compileId': cid, 'state': self.compiles[cid]['state']}
        elif endpoint == 'backtests/create':
            bid = f'backtest_{len(self.backtests) + 1}'
            pid = payload['projectId']
            result, chart = self.result(pid, bid, payload['backtestName'])
            result['parameterSet'] = dict(payload.get('parameters', {}))
            self.backtests[bid] = {'result': result, 'chart': chart}
            data = {'success': True, 'backtest': result}
        elif endpoint == 'backtests/read':
            data = {'success': True, 'backtest': self.backtests[payload['backtestId']]['result']}
        elif endpoint == 'backtests/list':
            data = {
                'success': True,
                'backtests': [x['result'] for x in self.backtests.values() if x['result']['projectId'] == payload['projectId']]
            }
        elif endpoint == 'backtests/chart/read':
            if self.chart_loading:
                self.chart_loading -= 1
                data = {'success': True, 'status': 'loading', 'progress': 0.5}
            else:
                data = {'success': True, 'chart': self.backtests[payload['backtestId']]['chart']}
        else:
            raise AssertionError('Unapproved fixture endpoint ' + endpoint)
        if endpoint in self.fail_after:
            self.fail_after.pop(endpoint)
            raise httpx.ReadTimeout('Lost response after real fixture side effect', request=request)
        return httpx.Response(200, json=data)

    def count(self, endpoint):
        return sum((e == endpoint for e, _, _ in self.calls))


def drive(service, clock, run_id, until='SUCCEEDED', limit=100):
    for _ in range(limit):
        row = service.get('qc_runs', run_id)
        if row['status'] == until:
            return row
        if row['status'] in ('FAILED', 'CANCELLED', 'DETACHED', 'NEEDS_RECONCILIATION', 'PAUSED'):
            raise AssertionError(f"Unexpected state {row['status']}: {row['error_code']} {row['error_message']}")
        service.tick()
        clock.advance()
    raise AssertionError('Fixture tick limit exceeded')
