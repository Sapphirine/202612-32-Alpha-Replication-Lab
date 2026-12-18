"""Aggregate research statistics executed in QC; never exports security data."""
import math
import numpy as np
import statsmodels.api as sm


def regression(y, x, lag, minimum):
    if len(y) < minimum:
        return {'status': 'INSUFFICIENT_DATA'}
    x = sm.add_constant(np.asarray(x, dtype=float), has_constant='add')
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('NONFINITE_REGRESSION_INPUT')
    if np.linalg.matrix_rank(x) < x.shape[1] or np.linalg.cond(x) > 1000000000000.0:
        return {'status': 'DEGENERATE_DESIGN'}
    fitted = sm.OLS(
        np.asarray(y, dtype=float),
        x,
        missing='raise'
    ).fit(
        cov_type='HAC',
        cov_kwds={'maxlags': lag, 'kernel': 'bartlett', 'use_correction': True},
        use_t=False
    )
    ci = np.asarray(fitted.conf_int(alpha=0.05))[0]
    values = [
        float(fitted.params[0]),
        float(fitted.bse[0]),
        float(fitted.pvalues[0]),
        float(ci[0]),
        float(ci[1])
    ]
    if not all((math.isfinite(x) for x in values)) or values[1] <= 0:
        return {'status': 'DEGENERATE_INFERENCE'}
    return dict(status='OK', alpha=values[0], se=values[1], p=values[2], lo=values[3], hi=values[4])


def aggregate_statistics(rows, factors, plan):
    result = {
        'ARL.Months': len(rows),
        'ARL.Complete': 'true',
        'ARL.Terminals': sum((r['terminal_count'] for r in rows)),
        'ARL.UniverseMin': min((r['eligible_count'] for r in rows)),
        'ARL.MeanTurnover': sum((r['traded_notional'] for r in rows)) / len(rows)
    }
    for label in ['gross', 'low', 'primary', 'high', 'stress']:
        result['ARL.Mean.' + label] = sum((r['net_' + label] for r in rows)) / len(rows)
    mean_test = regression(
        [r['net_primary'] for r in rows],
        np.empty((len(rows), 0)),
        plan['hac']['maxlags'],
        plan['minimum_inference_months']
    )
    for key, value in mean_test.items():
        result['ARL.MeanTest.' + ('Status' if key == 'status' else key)] = value
    if not factors:
        result.update({
            'ARL.FF3.Status': 'NOT_RUN_NO_FACTORS',
            'ARL.FF3_MOM.Status': 'NOT_RUN_NO_FACTORS',
            'ARL.RF': 'ZERO_CASH_ASSUMPTION'
        })
        return result
    result['ARL.RF'] = 'USER_FACTOR_SNAPSHOT'
    if any((r['month'] not in factors for r in rows)):
        raise ValueError('FACTOR_MONTH_MISSING')
    y = [r['net_primary'] for r in rows]
    for model, columns in [
        ('FF3', ['mkt_rf', 'smb', 'hml']),
        ('FF3_MOM', ['mkt_rf', 'smb', 'hml', 'mom'])
    ]:
        x = [[factors[r['month']][c] for c in columns] for r in rows]
        estimate = regression(y, x, plan['hac']['maxlags'], plan['minimum_inference_months'])
        for key, value in estimate.items():
            result[f'ARL.{model}.' + ('Status' if key == 'status' else key)] = value
    for lag in plan['hac']['sensitivity_lags']:
        estimate = regression(
            y,
            [[factors[r['month']][c] for c in ['mkt_rf', 'smb', 'hml']] for r in rows],
            lag,
            plan['minimum_inference_months']
        )
        for key, value in estimate.items():
            result[f'ARL.HAC{lag}.' + ('Status' if key == 'status' else key)] = value
    return result
