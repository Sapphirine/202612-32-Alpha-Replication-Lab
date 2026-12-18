"""Regression tests for the submitted parameter identity and valuation contracts."""
from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.domain.errors import LabError
from app.services.cloud import CloudResearch
from test_core import Symbol, make_wrapper, wrapper_plan


@pytest.fixture
def runtime_contract():
    fingerprint = 'a' * 64
    snapshot = {
        'fingerprint': fingerprint,
        'factor': {},
        'plan': {
            'start_month': '2021-01', 'end_month': '2021-12',
            'minimum_inference_months': 60,
            'hac': {'sensitivity_lags': [3, 12]},
            'held_price_policy': 'last_observed_close',
        },
    }
    raw = {
        'ARL.Protocol': 'qc-monthly-v0.4', 'ARL.Complete': 'true',
        'ARL.Months': '12', 'ARL.UniverseMin': '60', 'ARL.Terminals': '0',
        'ARL.MeanTurnover': '1.0', 'ARL.AccountInvalidOrders': '0',
        'ARL.HeldPricePolicy': 'last_observed_close', 'ARL.FilledEndpoints': '14',
    }
    for label in ('gross', 'low', 'primary', 'high', 'stress'):
        raw['ARL.Mean.' + label] = '0.01'
    for label in ('MeanTest', 'FF3', 'FF3_MOM', 'HAC3', 'HAC12'):
        raw['ARL.' + label + '.Status'] = 'INSUFFICIENT_DATA'
    service = CloudResearch.__new__(CloudResearch)
    return service, snapshot, raw, {'arl_fingerprint': fingerprint}


def test_fingerprint_uses_returned_parameters(runtime_contract):
    service, snapshot, raw, parameters = runtime_contract
    result = service._runtime(raw, snapshot, parameter_set=parameters)
    assert result['ARL.FingerprintSource'] == 'backtest_parameter_set'
    assert result['ARL.FilledEndpoints'] == 14


def test_conflicting_legacy_fingerprint_is_not_ignored(runtime_contract):
    service, snapshot, raw, parameters = runtime_contract
    raw['ARL.Fingerprint'] = 'b' * 64
    with pytest.raises(LabError, match='conflicting run identity'):
        service._runtime(raw, snapshot, parameter_set=parameters)


def test_no_returned_identity_is_not_treated_as_success(runtime_contract):
    service, snapshot, raw, _ = runtime_contract
    with pytest.raises(LabError, match='fingerprint'):
        service._runtime(raw, snapshot)


def test_wrong_returned_parameter_is_rejected(runtime_contract):
    service, snapshot, raw, _ = runtime_contract
    with pytest.raises(LabError, match='fingerprint'):
        service._runtime(raw, snapshot, {'arl_fingerprint': 'b' * 64})


def test_completion_remains_required(runtime_contract):
    service, snapshot, raw, parameters = runtime_contract
    raw['ARL.Complete'] = 'false'
    with pytest.raises(LabError, match='completion marker'):
        service._runtime(raw, snapshot, parameters)


@pytest.mark.parametrize('count', ['-1', '0.5', 'nan', 'inf'])
def test_invalid_fill_counts_are_rejected(runtime_contract, count):
    service, snapshot, raw, parameters = runtime_contract
    raw['ARL.FilledEndpoints'] = count
    with pytest.raises(ValueError, match='filled-endpoint count'):
        service._runtime(raw, snapshot, parameters)


def test_held_price_policy_must_match_snapshot(runtime_contract):
    service, snapshot, raw, parameters = runtime_contract
    raw['ARL.HeldPricePolicy'] = 'halt'
    with pytest.raises(ValueError, match='policy mismatch'):
        service._runtime(raw, snapshot, parameters)


def test_cloud_initialization_rejects_wrong_parameter(monkeypatch):
    algorithm = make_wrapper(monkeypatch, wrapper_plan())
    algorithm.parameters['arl_fingerprint'] = 'wrong'
    with pytest.raises(ValueError, match='FINGERPRINT_PARAMETER_MISMATCH'):
        algorithm.initialize()


def build_recovery(monkeypatch, bars, events=()):
    algorithm = make_wrapper(monkeypatch, wrapper_plan() | {'held_price_policy': 'last_observed_close'})
    symbol = Symbol('OFFLINE')
    algorithm.symbols = {str(symbol.id): symbol}
    globals_ = algorithm._recover_held_endpoints.__func__.__globals__
    class BarType:
        pass
    class DelistingType:
        pass
    monkeypatch.setitem(globals_, 'TradeBar', BarType)
    monkeypatch.setitem(globals_, 'Delisting', DelistingType)
    class History:
        def __getitem__(self, data_type):
            def query(*args, **kwargs):
                if data_type is BarType:
                    assert kwargs['fill_forward'] is False
                    return bars
                return events
            return query
    algorithm.history = History()
    return algorithm, str(symbol.id)


def bar(when, price, filled=False):
    return SimpleNamespace(end_time=datetime.fromisoformat(when), close=price, is_fill_forward=filled)


def test_last_observation_can_cover_multiple_sessions_without_future_data(monkeypatch):
    algorithm, sid = build_recovery(monkeypatch, [
        bar('2020-07-31T16:00:00', 100), bar('2020-08-27T16:00:00', 104),
        bar('2020-08-31T16:00:00', 999, filled=True), bar('2020-09-01T16:00:00', 200),
    ])
    prices = algorithm._recover_held_endpoints(sid, date(2020, 7, 31), date(2020, 8, 31), datetime(2020, 9, 1))
    assert prices == (100, 104)
    assert algorithm._held_endpoint_fills[(sid, date(2020, 8, 31))] == date(2020, 8, 27)
    assert algorithm.runtime['ARL.FilledEndpoints'] == '1'


def test_marked_source_date_is_reused(monkeypatch):
    algorithm, sid = build_recovery(monkeypatch, [
        bar('2020-08-27T16:00:00', 104), bar('2020-08-31T16:00:00', 106),
        bar('2020-09-30T16:00:00', 110),
    ])
    algorithm._held_endpoint_fills = {(sid, date(2020, 8, 31)): date(2020, 8, 27)}
    assert algorithm._recover_held_endpoints(sid, date(2020, 8, 31), date(2020, 9, 30), datetime(2020, 10, 1)) == (104, 110)
    assert algorithm.runtime['ARL.FilledEndpoints'] == '1'


def test_known_delisting_still_blocks_carrying(monkeypatch):
    algorithm, sid = build_recovery(monkeypatch, [
        bar('2020-07-31T16:00:00', 100), bar('2020-08-27T16:00:00', 104),
    ])
    algorithm.terminals[sid] = {'date': date(2020, 8, 28), 'price': 0}
    with pytest.raises(ValueError, match='HELD_DELISTING_REQUIRES_REVIEW'):
        algorithm._recover_held_endpoints(sid, date(2020, 7, 31), date(2020, 8, 31), datetime(2020, 9, 1))


def test_no_usable_history_still_blocks_execution(monkeypatch):
    algorithm, sid = build_recovery(monkeypatch, [])
    with pytest.raises(ValueError, match='HELD_PRIOR_PRICE_UNAVAILABLE'):
        algorithm._recover_held_endpoints(sid, date(2020, 7, 31), date(2020, 8, 31), datetime(2020, 9, 1))
