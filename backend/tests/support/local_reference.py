"""Deterministic overlapping-cohort engine. No HTTP, database, or model calls.

The accounting unit is P&L per $1 reference long notional, NOT a funded account NAV.
Each cohort has a 1/K long sleeve and a 1/K short sleeve. Terminal slots become RF
cash from the following month. The final terminal return is used exactly once.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable
import numpy as np
import pandas as pd
from app.domain.errors import LabError

@dataclass(frozen=True)

class EngineConfig:
    formation_months: int = 6
    holding_months: int = 6
    quantiles: int = 10
    min_eligible_assets: int = 30

@dataclass

class BacktestOutput:
    monthly: pd.DataFrame
    warmup: pd.DataFrame
    positions: pd.DataFrame
    cohorts: pd.DataFrame
    signals: pd.DataFrame


def run_backtest(
    equity: pd.DataFrame,
    factors: pd.DataFrame,
    start_month: str,
    end_month: str,
    config: EngineConfig=EngineConfig(),
    checkpoint: Callable[[str], None] | None=None
) -> BacktestOutput:
    """Run every available history month, then report only the frozen evaluation window.

    Availability flags are supplied at the start of a month. Current returns NEVER
    enter rankings. Missing current records with complete formation history cause
    an error rather than selecting assets based on future return availability.
    """
    j, k = (config.formation_months, config.holding_months)
    if j < 1 or k < 1 or config.quantiles < 2:
        raise ValueError('Invalid internal kernel configuration')
    first = pd.Period(equity.month.min(), freq='M')
    start, end = (pd.Period(start_month, freq='M'), pd.Period(end_month, freq='M'))
    if start < first + j + k - 1 or end < start:
        raise LabError(
            'INSUFFICIENT_WARMUP',
            f'Need at least J+K-1={j + k - 1} months before evaluation.'
        )
    if end > pd.Period(equity.month.max(), freq='M'):
        raise LabError('EQUITY_DATE_RANGE', 'Evaluation extends beyond the equity snapshot.')
    calendar = pd.period_range(first, end, freq='M').astype(str).tolist()
    assets = sorted(equity.asset_id.unique())
    returns = equity.pivot(
        index='month',
        columns='asset_id',
        values='ret_total'
    ).reindex(index=calendar, columns=assets)
    records = {(r.month, r.asset_id): r for r in equity.itertuples(index=False)}
    terminal_month = {r.asset_id: r.month for r in equity[equity.is_terminal].itertuples(index=False)}
    factor_map = factors.set_index('month')
    simulation_months = calendar[j:]
    missing_factors = [month for month in simulation_months if month not in factor_map.index]
    if missing_factors:
        raise LabError(
            'FACTOR_MONTH_MISSING',
            f'Missing factor/RF month: {missing_factors[0]}. No inner-join dropping is allowed.'
        )
    active: list[dict] = []
    previous_drifted: dict[str, float] = {}
    monthly_rows, position_rows, cohort_rows, signal_rows = ([], [], [], [])
    for index in range(j, len(calendar)):
        month = calendar[index]
        if checkpoint:
            checkpoint(month)
        active = [cohort for cohort in active if index - cohort['index'] < k]
        for cohort in active:
            for asset in cohort['winners'] + cohort['losers']:
                terminated_before = asset in terminal_month and terminal_month[asset] < month
                if not terminated_before and (month, asset) not in records:
                    raise LabError(
                        'HELD_RETURN_MISSING',
                        f'Held asset {asset} has no return in {month}; never fill it with zero.'
                    )
        history = returns.iloc[index - j:index]
        valid_history = history.notna().all()
        scores: list[tuple[float, str]] = []
        for asset in assets:
            if not bool(valid_history[asset]):
                continue
            if asset in terminal_month and terminal_month[asset] < month:
                continue
            current = records.get((month, asset))
            if current is None:
                raise LabError(
                    'ELIGIBILITY_METADATA_MISSING',
                    f'No start-of-month availability metadata for {asset} in {month}; cannot infer it from missing returns.'
                )
            if current.eligible_at_start:
                score = float(np.prod(1.0 + history[asset].to_numpy(dtype=float)) - 1.0)
                if not np.isfinite(score):
                    raise LabError(
                        'SIGNAL_NOT_FINITE',
                        'Compounded signal overflowed; review source units.'
                    )
                scores.append((score, asset))
        scores.sort(key=lambda value: (value[0], value[1]))
        count = len(scores)
        if count < config.min_eligible_assets:
            raise LabError(
                'UNIVERSE_TOO_SMALL',
                f'{month}: only {count} eligible assets; need {config.min_eligible_assets}.'
            )
        tail = count // config.quantiles
        if tail < 1:
            raise LabError('EMPTY_TAIL', 'No assets in winner or loser tail.')
        losers = [asset for _, asset in scores[:tail]]
        winners = [asset for _, asset in scores[-tail:]]
        for rank, (score, asset) in enumerate(scores, start=1):
            signal_rows.append({
                'formation_month': month,
                'signal_cutoff': calendar[index - 1],
                'asset_id': asset,
                'score': score,
                'rank': rank,
                'selected': 'long' if asset in winners else 'short' if asset in losers else 'none'
            })
        active.append({'index': index, 'month': month, 'winners': winners, 'losers': losers})
        target: dict[str, float] = defaultdict(float)
        cash = 0.0
        rf = float(factor_map.loc[month, 'rf'])
        for cohort in active:
            for direction, members in [(1, cohort['winners']), (-1, cohort['losers'])]:
                weight = direction / (k * len(members))
                for asset in members:
                    as_cash = asset in terminal_month and terminal_month[asset] < month
                    if as_cash:
                        cash += weight
                        realized = rf
                    else:
                        current = records.get((month, asset))
                        if current is None:
                            raise LabError(
                                'HELD_RETURN_MISSING',
                                f'Held asset {asset} has no return in {month}.'
                            )
                        realized = float(current.ret_total)
                        target[asset] += weight
                    cohort_rows.append({
                        'formation_month': cohort['month'],
                        'holding_month': month,
                        'asset_id': asset,
                        'slot': 'cash_rf' if as_cash else 'security',
                        'signed_slot_weight': weight,
                        'realized_return': realized
                    })
        target = {asset: value for asset, value in sorted(target.items()) if abs(value) > 1e-14}
        traded = sum((abs(target.get(a, 0.0) - previous_drifted.get(a, 0.0)) for a in sorted(set(target) | set(previous_drifted))))
        short = sum((-value for value in target.values() if value < 0))
        gross = cash * rf + sum((
            value * float(records[month, asset].ret_total) for asset,
            value in target.items()
        ))
        monthly_rows.append({
            'month': month,
            'gross_spread': gross,
            'traded_notional': traded,
            'short_notional': short,
            'gross_security_exposure': sum((abs(v) for v in target.values())),
            'net_cash_slot': cash,
            'active_cohorts': len(active),
            'eligible_assets': count,
            'is_evaluation': start_month <= month <= end_month
        })
        for asset, weight in target.items():
            position_rows.append({
                'month': month,
                'asset_id': asset,
                'target_weight': weight,
                'pretrade_weight': previous_drifted.get(asset, 0.0),
                'ret_total': float(records[month, asset].ret_total)
            })
        previous_drifted = {
            asset: weight * (1.0 + float(records[month, asset].ret_total)) for asset,
            weight in target.items() if not records[month, asset].is_terminal
        }
    all_monthly = pd.DataFrame(monthly_rows)
    evaluated = all_monthly[all_monthly.is_evaluation].reset_index(drop=True)
    if len(evaluated) != len(pd.period_range(start, end, freq='M')) or not (evaluated.active_cohorts == k).all():
        raise LabError(
            'INCOMPLETE_EVALUATION',
            'Every evaluation month must have exactly K active cohorts.'
        )
    return BacktestOutput(
        evaluated,
        all_monthly[~all_monthly.is_evaluation].reset_index(drop=True),
        pd.DataFrame(
            position_rows,
            columns=['month', 'asset_id', 'target_weight', 'pretrade_weight', 'ret_total']
        ),
        pd.DataFrame(cohort_rows),
        pd.DataFrame(signal_rows)
    )
