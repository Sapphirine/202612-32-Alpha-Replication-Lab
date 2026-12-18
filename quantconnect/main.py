from AlgorithmImports import *

from datetime import datetime, timedelta
import math

import pandas as pd

from momentum_core import (
    MomentumBook,
    add_months,
    months_between,
    score_from_endpoints,
)
from research_metrics import aggregate_statistics
from frozen_plan import PLAN, FACTORS, FINGERPRINT


class AlphaReplicationCloud(QCAlgorithm):
    """JT 6/6 implementation on a declared QC universe."""

    def initialize(self):
        if self.get_parameter('arl_fingerprint') != FINGERPRINT:
            raise ValueError('FINGERPRINT_PARAMETER_MISMATCH')

        if PLAN['account_simulation'] or PLAN['terminal_policy'] != 'halt':
            raise ValueError('UNSUPPORTED_EXECUTION_POLICY')

        expected_rules = {
            'formation_months': 6,
            'holding_months': 6,
            'gap_months': 0,
            'quantiles': 10,
        }

        if any(
            PLAN[key] != value
            for key, value in expected_rules.items()
        ):
            raise ValueError('UNSUPPORTED_EXTRACTED_RULES')

        self.plan = PLAN
        self.settings.daily_precise_end_time = True
        self.set_time_zone(TimeZones.NEW_YORK)

        first = datetime.strptime(
            add_months(PLAN['start_month'], -6) + '-01',
            '%Y-%m-%d',
        )

        last = datetime.strptime(
            add_months(PLAN['end_month'], 1) + '-01',
            '%Y-%m-%d',
        ) + timedelta(days=7)

        self.set_start_date(first.year, first.month, first.day)
        self.set_end_date(last.year, last.month, last.day)
        self.set_cash(1000000)

        self.universe_settings.resolution = Resolution.DAILY
        self.universe_settings.data_normalization_mode = (
            DataNormalizationMode.RAW
        )
        self.universe_settings.fill_forward = False
        self.universe_settings.asynchronous = False

        self.calendar = self.add_equity(
            'SPY',
            Resolution.DAILY,
            data_normalization_mode=DataNormalizationMode.RAW,
        ).symbol

        self.universe_settings.schedule.on(
            self.date_rules.month_start(self.calendar)
        )

        self.book = MomentumBook(
            PLAN['holding_months'],
            PLAN['quantiles'],
            PLAN['minimum_eligible_assets'],
        )

        self.symbols = {}
        self.terminals = {}
        self.done = False
        self.last_selection = None
        self.account_invalid_orders = 0
        self.metrics_rows = []

        self._universe = self.add_universe(self.select_universe)

        self.set_runtime_statistic('ARL.Complete', 'false')
        self.set_runtime_statistic('ARL.Protocol', 'qc-monthly-v0.4')
        self.set_runtime_statistic('ARL.AccountMode', 'NOT_RUN')
        self.set_runtime_statistic(
            'ARL.ReturnBasis',
            'ADJUSTED_CLOSE_RATIO_PROXY',
        )
        self.set_runtime_statistic(
            'ARL.TerminalPolicy',
            PLAN['terminal_policy'],
        )

        self.set_benchmark(lambda time: 1.0)

    def _series(self, frame, symbol, cutoff):
        if frame.empty:
            return {}

        try:
            series = frame.loc[symbol]['close']
        except KeyError:
            return {}

        points = {}

        for time, value in series.items():
            stamp = pd.Timestamp(time)

            if stamp.tzinfo is not None:
                stamp = stamp.tz_convert(
                    'America/New_York'
                ).tz_localize(None)

            if stamp.to_pydatetime() >= cutoff:
                continue

            if math.isfinite(float(value)) and float(value) > 0:
                points[stamp.date()] = float(value)

        return points

    def _histories(
        self,
        symbols,
        start,
        cutoff,
        mode=DataNormalizationMode.ADJUSTED,
    ):
        output = {}

        for i in range(0, len(symbols), 100):
            group = symbols[i:i + 100]

            frame = self.history(
                group,
                start,
                cutoff,
                Resolution.DAILY,
                fill_forward=False,
                data_normalization_mode=mode,
            )

            for symbol in group:
                output[str(symbol.id)] = self._series(
                    frame,
                    symbol,
                    cutoff,
                )

        return output

    def _calendar_endpoints(self, start, cutoff):
        raw = self._histories(
            [self.calendar],
            start,
            cutoff,
            DataNormalizationMode.RAW,
        )[str(self.calendar.id)]

        ends = {}

        for date in sorted(raw):
            ends[date.strftime('%Y-%m')] = date

        return ends

    def _recover_held_endpoints(
        self,
        sid,
        start_date,
        end_date,
        cutoff,
    ):
        """Use real endpoint prices or the last available real close."""

        policy = PLAN.get('held_price_policy', 'halt')

        if policy not in {'halt', 'last_observed_close'}:
            raise ValueError('UNSUPPORTED_HELD_PRICE_POLICY')

        fills = getattr(self, '_held_endpoint_fills', {})

        request_start = datetime.strptime(
            add_months(start_date.strftime('%Y-%m'), -7) + '-01',
            '%Y-%m-%d',
        )

        for target in (start_date, end_date):
            source = fills.get((sid, target))

            if source is not None:
                request_start = min(
                    request_start,
                    datetime.combine(
                        source,
                        datetime.min.time(),
                    ),
                )

        symbol = self.symbols[sid]
        points = {}

        bars = self.history[TradeBar](
            symbol,
            request_start,
            cutoff,
            Resolution.DAILY,
            fill_forward=False,
            data_normalization_mode=DataNormalizationMode.ADJUSTED,
        )

        for bar in bars:
            if bar.is_fill_forward:
                continue

            stamp = pd.Timestamp(bar.end_time)

            if stamp.tzinfo is not None:
                stamp = stamp.tz_convert(
                    'America/New_York'
                ).tz_localize(None)

            if stamp.to_pydatetime() > cutoff:
                continue

            session = (
                stamp - pd.Timedelta(microseconds=1)
            ).date()

            if session > end_date:
                continue

            price = float(bar.close)

            if not math.isfinite(price) or price <= 0:
                raise ValueError(
                    f'INVALID_REAL_DAILY_PRICE: date={session}'
                )

            points[session] = price

        selected = {}

        for target in (start_date, end_date):
            source = fills.get((sid, target))

            if source is None:
                if target in points:
                    source = target

                elif policy == 'last_observed_close':
                    source = max(
                        (day for day in points if day <= target),
                        default=None,
                    )

                else:
                    raise ValueError(
                        f'HELD_MONTH_ENDPOINT_MISSING: '
                        f'symbol_id={sid}, date={target}'
                    )

            if source is None or source not in points:
                raise ValueError(
                    f'HELD_PRIOR_PRICE_UNAVAILABLE: '
                    f'symbol_id={sid}, target={target}'
                )

            if source > target:
                raise ValueError(
                    'FORWARD_LOOKING_PRICE_REJECTED'
                )

            selected[target] = source

        carries = {
            target: source
            for target, source in selected.items()
            if source != target
        }

        if carries:
            known = self.terminals.get(sid)

            if known and known['date'] <= end_date:
                raise ValueError(
                    f'HELD_DELISTING_REQUIRES_REVIEW: '
                    f'symbol_id={sid}'
                )

            try:
                events = list(
                    self.history[Delisting](
                        symbol,
                        request_start,
                        cutoff,
                        Resolution.DAILY,
                    )
                )

            except Exception as exc:
                raise ValueError(
                    f'DELISTING_CHECK_UNAVAILABLE: '
                    f'symbol_id={sid}'
                ) from exc

            for event in events:
                if (
                    event.type == DelistingType.DELISTED
                    and pd.Timestamp(event.end_time).date()
                    <= end_date
                ):
                    raise ValueError(
                        f'HELD_DELISTING_REQUIRES_REVIEW: '
                        f'symbol_id={sid}'
                    )

            for target, source in carries.items():
                fills[(sid, target)] = source

            self._held_endpoint_fills = fills

            self.set_runtime_statistic(
                'ARL.FilledEndpoints',
                str(len(fills)),
            )

        return (
            points[selected[start_date]],
            points[selected[end_date]],
        )

    def _settle_previous(self, cutoff, histories, ends):
        if not self.book.pending:
            return

        month = self.book.month
        previous = add_months(month, -1)

        if previous not in ends or month not in ends:
            raise ValueError('CALENDAR_ENDPOINT_MISSING')

        start_date = ends[previous]
        end_date = ends[month]

        realized = {}
        fills = getattr(self, '_held_endpoint_fills', {})

        for sid in sorted(self.book.members()):
            event = self.terminals.get(sid)

            if event and event['date'] <= end_date:
                raise ValueError(
                    f'HELD_DELISTING_REQUIRES_REVIEW: '
                    f'symbol_id={sid}, month={month}'
                )

            points = histories.get(sid, {})

            beginning = points.get(start_date)
            ending = points.get(end_date)

            reuse_mark = (
                (sid, start_date) in fills
                or (sid, end_date) in fills
            )

            if beginning is None or ending is None or reuse_mark:
                beginning, ending = self._recover_held_endpoints(
                    sid,
                    start_date,
                    end_date,
                    cutoff,
                )

            if not all(
                math.isfinite(price) and price > 0
                for price in (beginning, ending)
            ):
                raise ValueError(
                    f'INVALID_HELD_PRICE: '
                    f'symbol_id={sid}, month={month}'
                )

            realized[sid] = ending / beginning - 1.0

        rf = FACTORS[month]['rf'] if FACTORS else 0.0

        row = self.book.settle(
            month,
            realized,
            rf,
            [],
            PLAN['primary_cost_bps'],
            PLAN['annual_borrow_bps'],
        )

        if PLAN['start_month'] <= month <= PLAN['end_month']:
            if row['active_cohorts'] != 6:
                raise ValueError('INCOMPLETE_COHORT_WARMUP')

            self.metrics_rows.append(row)

            for label in [
                'gross',
                'low',
                'primary',
                'high',
                'stress',
            ]:
                self.plot(
                    'ARL Monthly',
                    label,
                    row['net_' + label],
                )

    def select_universe(self, fundamentals):
        current = self.time.strftime('%Y-%m')

        if self.done or current == self.last_selection:
            return Universe.UNCHANGED

        cutoff = datetime(
            self.time.year,
            self.time.month,
            1,
        )

        history_start = datetime.strptime(
            add_months(current, -7) + '-01',
            '%Y-%m-%d',
        )

        candidates = []
        fundamental_count = 0

        if current <= PLAN['end_month']:
            exchanges = {'NYSE', 'NYS', 'AMEX', 'ASE'}

            if PLAN['universe'] != 'NYSE_AMEX_common':
                exchanges.add('NAS')

            for f in fundamentals:
                fundamental_count += 1
                ref = f.security_reference

                exchange = str(
                    f.company_reference.primary_exchange_id
                ).strip().upper()

                if (
                    f.has_fundamental_data
                    and exchange in exchanges
                    and ref.security_type == 'ST00000001'
                    and ref.is_primary_share
                    and not ref.is_depositary_receipt
                    and float(f.price) >= PLAN['minimum_price']
                    and math.isfinite(float(f.dollar_volume))
                    and float(f.dollar_volume) > 0
                ):
                    candidates.append(f)

            candidates.sort(
                key=lambda f: (
                    -float(f.dollar_volume),
                    str(f.symbol.id),
                )
            )

            if PLAN['universe_cap']:
                candidates = candidates[:PLAN['universe_cap']]

            for f in candidates:
                self.symbols[str(f.symbol.id)] = f.symbol

        requested = {
            str(f.symbol.id): f.symbol
            for f in candidates
        }

        for sid in self.book.members():
            requested[sid] = self.symbols[sid]

        histories = self._histories(
            list(requested.values()),
            history_start,
            cutoff,
        )

        ends = self._calendar_endpoints(
            history_start,
            cutoff,
        )

        self._settle_previous(
            cutoff,
            histories,
            ends,
        )

        if current > PLAN['end_month']:
            self._finish()
            self.done = True
            self.quit('ARL research window completed.')

            return Universe.UNCHANGED

        needed = months_between(
            add_months(current, -7),
            add_months(current, -1),
        )

        if any(month not in ends for month in needed):
            raise ValueError('SIGNAL_CALENDAR_MISSING')

        scores = {}

        for f in candidates:
            sid = str(f.symbol.id)
            points = histories.get(sid, {})

            values = {
                month: points.get(ends[month])
                for month in needed
            }

            score = score_from_endpoints(
                values,
                needed,
            )

            if score is not None:
                scores[sid] = score

        if len(scores) < self.book.minimum_assets:
            history_count = sum(
                bool(histories.get(str(f.symbol.id)))
                for f in candidates
            )

            raise ValueError(
                f'INSUFFICIENT_ELIGIBLE_UNIVERSE: '
                f'month={current}, '
                f'fundamentals={fundamental_count}, '
                f'candidates={len(candidates)}, '
                f'nonempty_histories={history_count}, '
                f'complete_scores={len(scores)}, '
                f'minimum={self.book.minimum_assets}'
            )

        self.book.form(current, scores)
        self.last_selection = current

        return list({
            self.symbols[sid]
            for sid in self.book.members()
        })

    def on_data(self, data):
        for symbol, event in data.delistings.items():
            sid = str(symbol.id)

            if (
                event.type == DelistingType.DELISTED
                and sid in self.book.members()
            ):
                self.terminals[sid] = {
                    'date': self.time.date(),
                    'price': float(event.price),
                }

    def _finish(self):
        expected = months_between(
            PLAN['start_month'],
            PLAN['end_month'],
        )

        if [
            row['month']
            for row in self.metrics_rows
        ] != expected:
            raise ValueError('INCOMPLETE_EVALUATION')

        stats = aggregate_statistics(
            self.metrics_rows,
            FACTORS,
            PLAN,
        )

        stats['ARL.HeldPricePolicy'] = PLAN.get(
            'held_price_policy',
            'halt',
        )

        stats['ARL.FilledEndpoints'] = len(
            getattr(self, '_held_endpoint_fills', {})
        )

        stats['ARL.AccountInvalidOrders'] = (
            self.account_invalid_orders
        )

        for name, value in stats.items():
            self.set_runtime_statistic(
                name,
                (
                    format(value, '.17g')
                    if isinstance(value, float)
                    else str(value)
                ),
            )

    def on_end_of_algorithm(self):
        if not self.done:
            self.set_runtime_statistic(
                'ARL.Complete',
                'false',
            )

            self.set_runtime_statistic(
                'ARL.EndReason',
                'EVALUATION_NOT_FINALIZED',
            )
