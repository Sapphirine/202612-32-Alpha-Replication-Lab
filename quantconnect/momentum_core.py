"""Pure monthly research ledger, independent of LEAN, HTTP and SQLite.

One dollar reference long notional; not account NAV. This module is also imported
by offline tests. Securities are identified by their stable QC SID, never ticker.
"""
from __future__ import annotations
from collections import defaultdict
import math


def ordinal(month: str) -> int:
    y, m = map(int, month.split('-'))
    if not 1 <= m <= 12:
        raise ValueError('INVALID_MONTH')
    return y * 12 + m - 1


def add_months(month: str, amount: int) -> str:
    y, m = divmod(ordinal(month) + amount, 12)
    return f'{y:04d}-{m + 1:02d}'


def months_between(start, end):
    return [add_months(start, i) for i in range(ordinal(end) - ordinal(start) + 1)]


def score_from_endpoints(values: dict, expected_months: list[str]) -> float | None:
    """Require all J+1 consecutive endpoint observations, not just two prices."""
    data = [values.get(m) for m in expected_months]
    if any((v is None or not math.isfinite(v) or v <= 0 for v in data)):
        return None
    return data[-1] / data[0] - 1


class MomentumBook:

    def __init__(self, holding_months=6, quantiles=10, minimum_assets=30):
        self.k, self.quantiles, self.minimum_assets = (holding_months, quantiles, minimum_assets)
        self.cohorts = []
        self.terminated = set()
        self.target = {}
        self.previous_drifted = {}
        self.month = None
        self.pending = False
        self.cash = 0.0
        self.trade = 0.0
        self.rows = []

    def members(self):
        return {a for c in self.cohorts for a in c['long'] + c['short'] if a not in self.terminated}

    def form(self, month: str, scores: dict[str, float]):
        if self.pending:
            raise ValueError('UNSETTLED_MONTH')
        if self.month and ordinal(month) != ordinal(self.month) + 1:
            raise ValueError('NONCONSECUTIVE_MONTH')
        eligible = [
            (float(s), a) for a,
            s in scores.items() if a not in self.terminated and math.isfinite(s)
        ]
        eligible.sort(key=lambda x: (x[0], x[1]))
        if len(eligible) < self.minimum_assets:
            raise ValueError('INSUFFICIENT_ELIGIBLE_UNIVERSE')
        self.cohorts = [c for c in self.cohorts if ordinal(month) - ordinal(c['month']) < self.k]
        n = len(eligible) // self.quantiles
        self.cohorts.append({
            'month': month,
            'long': [a for _, a in eligible[-n:]],
            'short': [a for _, a in eligible[:n]]
        })
        target = defaultdict(float)
        cash = 0.0
        for cohort in self.cohorts:
            for side, sign in [('long', 1), ('short', -1)]:
                for asset in cohort[side]:
                    weight = sign / (self.k * len(cohort[side]))
                    if asset in self.terminated:
                        cash += weight
                    else:
                        target[asset] += weight
        self.target = {a: w for a, w in sorted(target.items()) if abs(w) > 1e-14}
        self.cash = cash
        self.trade = sum((abs(self.target.get(a, 0) - self.previous_drifted.get(a, 0)) for a in sorted(set(self.target) | set(self.previous_drifted))))
        self.month = month
        self.pending = True
        self.eligible_count = len(eligible)
        return dict(self.target)

    def settle(self, month, returns, rf=0.0, terminal_assets=(), cost_bps=10, borrow_bps=300):
        if not self.pending or month != self.month:
            raise ValueError('INVALID_SETTLEMENT_MONTH')
        required = self.members()
        if not required <= returns.keys():
            raise ValueError('HELD_RETURN_MISSING')
        if not math.isfinite(rf):
            raise ValueError('INVALID_RF')
        for a in required:
            if not math.isfinite(returns[a]) or returns[a] < -1:
                raise ValueError('INVALID_HELD_RETURN')
        terminal = set(terminal_assets) & required
        gross = sum((w * returns[a] for a, w in self.target.items())) + self.cash * rf
        short = sum((-w for w in self.target.values() if w < 0))
        row = {
            'month': month,
            'gross_spread': gross,
            'traded_notional': self.trade,
            'short_notional': short,
            'long_notional': sum((w for w in self.target.values() if w > 0)),
            'cash_net_weight': self.cash,
            'active_cohorts': len(self.cohorts),
            'eligible_count': self.eligible_count,
            'terminal_count': len(terminal)
        }
        for label, cost, borrow in [
            ('gross', 0, 0),
            ('low', 5, 300),
            ('primary', cost_bps, borrow_bps),
            ('high', 25, 300),
            ('stress', 25, 500)
        ]:
            row['net_' + label] = gross - self.trade * cost / 10000 - short * borrow / 10000 / 12
        self.previous_drifted = {
            a: w * (1 + returns[a]) for a,
            w in self.target.items() if a not in terminal
        }
        self.terminated.update(terminal)
        self.pending = False
        self.rows.append(row)
        return row
