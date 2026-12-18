"""Offline cross-engine checks. No LEAN runtime or market data is used."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace, ModuleType
import math
import numpy as np
import pandas as pd
import pytest
from app.config import ROOT
from support.data import parse_csv
from support.local_reference import run_backtest, EngineConfig
CORE = ROOT / 'quantconnect'
sys.path.insert(0, str(CORE))
from momentum_core import MomentumBook, add_months, months_between, score_from_endpoints
from research_metrics import aggregate_statistics, regression


def drive_core(equity, factors, start, end, j=6, k=6, minimum=30, formation_start=None):
    ret = equity.pivot(index='month', columns='asset_id', values='ret_total')
    eligible = equity.set_index(['month', 'asset_id']).eligible_at_start
    rf = factors.set_index('month').rf.to_dict()
    terminal = {(r.month, r.asset_id) for r in equity.itertuples() if r.is_terminal}
    book = MomentumBook(k, 10, minimum)
    formation_start = formation_start or add_months(ret.index.min(), j)
    for month in months_between(formation_start, end):
        hist = ret.reindex(months_between(add_months(month, -j), add_months(month, -1)))
        scores = {a: float(np.prod(1 + hist[a].values) - 1) for a in ret.columns if hist[a].notna().all() and eligible.get((month, a), False)}
        book.form(month, scores)
        returns = {a: float(ret.loc[month, a]) for a in book.members() if month in ret.index and pd.notna(ret.loc[month, a])}
        book.settle(
            month,
            returns,
            rf.get(month, 0),
            [a for a in book.members() if (month, a) in terminal]
        )
    return (book, pd.DataFrame([r for r in book.rows if start <= r['month'] <= end]))


def test_cloud_core_hand_calculated_oracle(oracle):
    equity, factors = oracle
    book, out = drive_core(equity, factors, '2020-04', '2020-06', j=2, k=2, minimum=10)
    assert list(out.gross_spread) == pytest.approx([0, 0.05, 0.03], abs=1e-12)
    assert list(out.traded_notional) == pytest.approx([1, 2, 0.05], abs=1e-12)
    assert list(out.net_primary) == pytest.approx([-0.001, 0.0455, 0.02745], abs=1e-12)


def test_full_synthetic_cloud_core_matches_existing_local_engine():
    equity, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_equity.csv').read_bytes(),
        'equity_monthly'
    )
    factors, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_factors.csv').read_bytes(),
        'factor_monthly'
    )
    local = run_backtest(equity, factors, '2021-01', '2025-12').monthly
    local['long_notional'] = local.gross_security_exposure - local.short_notional
    book, cloud = drive_core(equity, factors, '2021-01', '2025-12', formation_start='2020-07')
    for col in ['gross_spread', 'traded_notional', 'short_notional', 'long_notional']:
        np.testing.assert_allclose(cloud[col], local[col], atol=1e-12, rtol=1e-12)
    assert set(cloud.active_cohorts) == {6}
    assert len(book.rows) == 66 and len(cloud) == 60


def test_six_prior_formations_needed_to_match_first_trade_not_only_five():
    equity, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_equity.csv').read_bytes(),
        'equity_monthly'
    )
    factors, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_factors.csv').read_bytes(),
        'factor_monthly'
    )
    _, correct = drive_core(equity, factors, '2021-01', '2021-01', formation_start='2020-07')
    _, too_short = drive_core(equity, factors, '2021-01', '2021-01', formation_start='2020-08')
    assert correct.iloc[0].gross_spread == pytest.approx(too_short.iloc[0].gross_spread)
    assert abs(correct.iloc[0].traded_notional - too_short.iloc[0].traded_notional) > 1e-08


def test_current_and_future_returns_do_not_change_current_selection(oracle):
    eq, fac = oracle
    first, _ = drive_core(eq, fac, '2020-03', '2020-04', 2, 2, 10)
    changed = eq.copy()
    changed.loc[changed.month == '2020-04', 'ret_total'] = 0.75
    second, _ = drive_core(changed, fac, '2020-03', '2020-04', 2, 2, 10)
    assert first.cohorts == second.cohorts
    assert first.target == second.target
    assert first.trade == second.trade


def test_net_zero_members_are_still_data_requirements(oracle):
    eq, fac = oracle
    book, _ = drive_core(eq, fac, '2020-03', '2020-03', 2, 2, 10)
    book.form(
        '2020-04',
        dict(zip(
            'ABCDEFGHIJ',
            [0.092, 0.0602, 0.029, 0.0135, 0.00485, -0.02525, -0.0465, -0.071, -0.092, -0.128]
        ))
    )
    assert book.target == {}
    assert book.members() == {'A', 'J'}
    with pytest.raises(ValueError, match='HELD_RETURN_MISSING'):
        book.settle('2020-04', {'A': 0.1})


def test_terminal_applied_once_then_signed_cash():
    book = MomentumBook(2, 10, 10)
    scores = {str(i): i for i in range(10)}
    book.form('2020-01', scores)
    first = book.settle('2020-01', {'0': -0.1, '9': -0.5}, terminal_assets=['9'])
    assert first['terminal_count'] == 1 and '9' not in book.previous_drifted
    scores['10'] = 10
    book.form('2020-02', scores)
    assert book.cash == pytest.approx(0.5) and '9' not in book.members()
    second = book.settle('2020-02', {a: 0 for a in book.members()}, rf=0.01)
    assert second['gross_spread'] == pytest.approx(0.005) and second['terminal_count'] == 0


def test_pending_and_nonconsecutive_months_rejected():
    b = MomentumBook(2, 10, 10)
    scores = {str(i): i for i in range(10)}
    b.form('2020-01', scores)
    with pytest.raises(ValueError, match='UNSETTLED'):
        b.form('2020-02', scores)
    b.settle('2020-01', {a: 0 for a in b.members()})
    with pytest.raises(ValueError, match='NONCONSECUTIVE'):
        b.form('2020-03', scores)


def test_tie_order_is_stable_and_no_liquidity_reranking_in_book():
    b = MomentumBook(6, 10, 30)
    target = b.form('2020-01', {f'A{i:02d}': 0 for i in reversed(range(30))})
    assert b.cohorts[0]['short'] == ['A00', 'A01', 'A02']
    assert b.cohorts[0]['long'] == ['A27', 'A28', 'A29']
    assert sum((w for w in target.values() if w > 0)) == pytest.approx(1 / 6)

@pytest.mark.parametrize('bad', [None, float('nan'), 0, -1])

def test_signal_requires_every_positive_endpoint(bad):
    months = months_between('2020-01', '2020-07')
    values = dict(zip(months, range(100, 107)))
    assert score_from_endpoints(values, months) == pytest.approx(0.06)
    values['2020-04'] = bad
    assert score_from_endpoints(values, months) is None


def test_regression_has_no_factor_fabrication_and_insufficient_is_not_zero():
    rows = [dict(
        month='2024-01',
        terminal_count=0,
        eligible_count=30,
        traded_notional=1,
        **{'net_' + x: 0.01 for x in ['gross', 'low', 'primary', 'high', 'stress']}
    )]
    plan = {'hac': {'maxlags': 6, 'sensitivity_lags': [3, 12]}, 'minimum_inference_months': 60}
    stats = aggregate_statistics(rows, {}, plan)
    assert stats['ARL.FF3.Status'] == 'NOT_RUN_NO_FACTORS'
    assert 'ARL.FF3.alpha' not in stats
    assert regression([0.1], [[0.02, 0.03, 0.04]], 6, 60) == {'status': 'INSUFFICIENT_DATA'}


def test_cloud_statistics_follow_frozen_hac_and_match_statsmodels():
    import statsmodels.api as sm
    rng = np.random.default_rng(1)
    n = 84
    x = rng.normal(0, 0.03, (n, 4))
    y = 0.003 + x @ np.array([0.2, 0.1, -0.1, 0.05]) + rng.normal(0, 0.01, n)
    names = months_between('2010-01', '2016-12')
    rows = [
        dict(
            month=m,
            terminal_count=0,
            eligible_count=60,
            traded_notional=0.5,
            **{'net_' + label: y[i] for label in ['gross', 'low', 'primary', 'high', 'stress']}
        ) for i,
        m in enumerate(names)
    ]
    factors = {m: dict(zip(['mkt_rf', 'smb', 'hml', 'mom'], x[i])) for i, m in enumerate(names)}
    plan = {'hac': {'maxlags': 4, 'sensitivity_lags': [2, 8]}, 'minimum_inference_months': 60}
    stats = aggregate_statistics(rows, factors, plan)
    fit = sm.OLS(y, sm.add_constant(x[:, :3])).fit(
        cov_type='HAC',
        cov_kwds={'maxlags': 4, 'kernel': 'bartlett', 'use_correction': True},
        use_t=False
    )
    assert stats['ARL.FF3.alpha'] == pytest.approx(fit.params[0])
    assert stats['ARL.FF3.se'] == pytest.approx(fit.bse[0])
    assert stats['ARL.HAC2.Status'] == 'OK' and stats['ARL.HAC8.Status'] == 'OK'
    assert 'ARL.HAC3.Status' not in stats


class Symbol:

    def __init__(self, name):
        self.id = name

    def __hash__(self):
        return hash(self.id)

    def __eq__(self, other):
        return isinstance(other, Symbol) and self.id == other.id

    def __str__(self):
        return self.id


class OfflineAlgorithm:
    """Small duck-type facade, NOT LEAN: verifies our wrapper's data boundary only."""

    def __init__(self):
        self.settings = SimpleNamespace()
        self.universe_settings = SimpleNamespace(schedule=SimpleNamespace(on=lambda *_: None))
        self.date_rules = SimpleNamespace(month_start=lambda *_: 'monthly')
        self.portfolio = {}
        self.runtime = {}
        self.plots = []
        self.history_calls = []
        self.quit_reason = None

    def get_parameter(self, name):
        return self.parameters.get(name)

    def set_time_zone(self, *a):
        pass

    def set_start_date(self, *a):
        self.start_date = a

    def set_end_date(self, *a):
        self.end_date = a

    def set_cash(self, *a):
        pass

    def add_equity(self, *a, **kw):
        return SimpleNamespace(symbol=Symbol('SPY'))

    def add_universe(self, f):
        return f

    def set_benchmark(self, *a):
        pass

    def set_runtime_statistic(self, k, v):
        self.runtime[k] = v

    def plot(self, *a):
        self.plots.append((self.time, a))

    def quit(self, message):
        self.quit_reason = message

    def history(self, symbols, start, end, resolution, **kw):
        self.history_calls.append((list(symbols), start, end, kw))
        data = []
        for symbol in symbols:
            for date, value in self.prices[symbol.id].items():
                if start <= date <= end:
                    data.append((symbol, date, value))
        index = pd.MultiIndex.from_tuples([(s, t) for s, t, _ in data], names=['symbol', 'time'])
        return pd.DataFrame({'close': [v for _, _, v in data]}, index=index)


def make_wrapper(monkeypatch, plan, factors=None):
    imports = ModuleType('AlgorithmImports')
    imports.QCAlgorithm = OfflineAlgorithm
    imports.TimeZones = SimpleNamespace(NEW_YORK='America/New_York')
    imports.Resolution = SimpleNamespace(DAILY='Daily')
    imports.DataNormalizationMode = SimpleNamespace(RAW='Raw', ADJUSTED='Adjusted')
    imports.Universe = SimpleNamespace(UNCHANGED=object())
    imports.DelistingType = SimpleNamespace(DELISTED='delisted')
    imports.OrderStatus = SimpleNamespace(INVALID='invalid')
    frozen = ModuleType('frozen_plan')
    frozen.PLAN = plan
    frozen.FACTORS = factors or {}
    frozen.FINGERPRINT = 'offline-facade-not-a-market-run'
    monkeypatch.setitem(sys.modules, 'AlgorithmImports', imports)
    monkeypatch.setitem(sys.modules, 'frozen_plan', frozen)
    spec = importlib.util.spec_from_file_location('offline_qc_entry', CORE / 'main.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    obj = module.AlphaReplicationCloud()
    obj.parameters = {"arl_fingerprint": frozen.FINGERPRINT}
    obj.initialize()
    return obj


def wrapper_plan():
    return dict(
        formation_months=6, holding_months=6, gap_months=0, quantiles=10, minimum_eligible_assets=30,
        start_month='2021-01',
        end_month='2025-12',
        universe='NYSE_AMEX_common',
        universe_cap=0,
        minimum_price=0,
        primary_cost_bps=10,
        annual_borrow_bps=300,
        terminal_policy='halt',
        account_simulation=False,
        hac={'maxlags': 6, 'sensitivity_lags': [3, 12]},
        minimum_inference_months=60
    )


def test_lean_wrapper_offline_facade_matches_full_synthetic_ledger(monkeypatch):
    equity, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_equity.csv').read_bytes(),
        'equity_monthly'
    )
    factors, _ = parse_csv(
        (ROOT / 'backend/tests/fixtures/demo_factors.csv').read_bytes(),
        'factor_monthly'
    )
    fdict = {r.month: {k: getattr(r, k) for k in [
        'mkt_rf',
        'smb',
        'hml',
        'mom',
        'rf'
    ]} for r in factors.itertuples()}
    algorithm = make_wrapper(monkeypatch, wrapper_plan(), fdict)
    from datetime import datetime
    prices = {}
    fundamentals = []
    for aid, frame in equity.groupby('asset_id'):
        value = 100
        points = {pd.Timestamp('2013-12-31 16:00').to_pydatetime(): value}
        for r in frame.itertuples():
            value *= 1 + r.ret_total
            stamp = (pd.Period(r.month).to_timestamp('M') + pd.Timedelta(hours=16)).to_pydatetime()
            points[stamp] = value
        points[datetime(2026, 1, 1)] = 1e+20
        prices[aid] = points
        fundamentals.append(SimpleNamespace(
            symbol=Symbol(aid),
            has_fundamental_data=True,
            security_reference=SimpleNamespace(
                security_type='ST00000001',
                is_primary_share=True,
                is_depositary_receipt=False
            ),
            company_reference=SimpleNamespace(primary_exchange_id='NYS'),
            price=100,
            dollar_volume=1000000
        ))
    calendar = {date: 100 for date in next(iter(prices.values()))}
    prices['SPY'] = calendar
    algorithm.prices = prices
    for month in months_between('2020-07', '2026-01'):
        algorithm.time = datetime.strptime(month + '-01', '%Y-%m-%d')
        algorithm.select_universe(fundamentals)
    assert algorithm.done and algorithm.runtime['ARL.Complete'] == 'true'
    assert algorithm.runtime['ARL.Months'] == '60' and algorithm.start_date == (2020, 7, 1)
    observed = pd.DataFrame(algorithm.metrics_rows)
    local = run_backtest(equity, factors, '2021-01', '2025-12').monthly
    local['long_notional'] = local.gross_security_exposure - local.short_notional
    for col in ['gross_spread', 'traded_notional', 'short_notional', 'long_notional']:
        np.testing.assert_allclose(observed[col], local[col], atol=1e-12, rtol=1e-12)
    assert len(algorithm.plots) == 300
    assert all((call[3]['fill_forward'] is False for call in algorithm.history_calls))
    assert 'SYN' not in str(algorithm.runtime) + str(algorithm.plots)


def test_strict_delisting_fails_instead_of_silent_zero(monkeypatch):
    from datetime import datetime, date
    a = make_wrapper(monkeypatch, wrapper_plan())
    a.book = MomentumBook(2, 10, 10)
    a.book.form('2021-01', {str(i): i for i in range(10)})
    a.terminals = {'9': {'date': date(2021, 1, 20), 'price': 0}}
    history = {
        '0': {date(2020, 12, 31): 100, date(2021, 1, 31): 100},
        '9': {date(2020, 12, 31): 100, date(2021, 1, 20): 50}
    }
    with pytest.raises(ValueError, match='HELD_DELISTING_REQUIRES_REVIEW'):
        a._settle_previous(
            datetime(2021, 2, 1),
            history,
            {'2020-12': date(2020, 12, 31), '2021-01': date(2021, 1, 31)}
        )


def test_unfinalized_wrapper_never_publishes_complete(monkeypatch):
    a = make_wrapper(monkeypatch, wrapper_plan())
    a.on_end_of_algorithm()
    assert a.runtime['ARL.Complete'] == 'false'


@pytest.mark.parametrize("change", [
    {"account_simulation": True}, {"terminal_policy": "provider_settlement_proxy"},
])
def test_removed_execution_policies_are_rejected(monkeypatch, change):
    plan = wrapper_plan() | change
    with pytest.raises(ValueError, match="UNSUPPORTED_EXECUTION_POLICY"):
        make_wrapper(monkeypatch, plan)


@pytest.mark.parametrize("change", [
    {"formation_months": 12}, {"holding_months": 3}, {"gap_months": 1}, {"quantiles": 5},
])
def test_cloud_wrapper_must_execute_supported_extracted_rules(monkeypatch, change):
    with pytest.raises(ValueError, match="UNSUPPORTED_EXTRACTED_RULES"):
        make_wrapper(monkeypatch, wrapper_plan() | change)


def test_research_wrapper_has_no_order_submission_methods():
    import ast
    tree = ast.parse((CORE / "main.py").read_text())
    calls = {node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert not calls & {"market_order", "market_on_open_order", "set_holdings", "liquidate"}
