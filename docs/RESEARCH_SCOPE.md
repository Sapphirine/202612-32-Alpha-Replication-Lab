# Research scope and accounting

## What is tested

The supported target is Jegadeesh and Titman (1993), *Returns to Buying Winners and Selling Losers: Implications for Stock Market Efficiency*. The program does not bundle that copyrighted paper. AI must analyze the uploaded text and find evidence for its selected no-gap 6/6 variant.

Eight rule fields are gated: formation length, holding length, gap, number of groups, weighting/rebalancing, overlapping cohorts, long/short direction and NYSE/AMEX universe. Supported values are 6, 6, 0, 10, equal-monthly, true, long-winners/short-losers and NYSE/AMEX. A fixed implementation is a supported execution capability, not a source of missing extracted evidence.

This is a subsequent-sample strategy test, not reproduction of every table or the original 1965–1989 CRSP sample. The executable minimum start is 2005 because provider universe coverage is an additional constraint. No parameter optimization or best-window search is implemented. Choosing dates after inspecting results is still selection; an already viewed historical window is not a globally unseen future holdout.

## Market data and universe

QC supplies data inside its platform. The algorithm uses historical provider universe records, NYSE/AMEX exchange indicators, common-primary-share flags, fundamental coverage and positive dollar volume. No project count cap or minimum-price floor is imposed. This provider-defined universe is not CRSP share-code equivalence; survivorship and point-in-time properties are not independently certified by this application.

Adjusted month-end close ratios are a declared provider return proxy. They are not an independent reconstruction of CRSP daily total returns. The monthly signal uses six completed return months requiring seven month-end price points. Candidate histories and held securities are read without fill-forward. Held securities remain requested even if cohort exposures cancel to zero.

Each month forms a decile cohort. Cohort membership lasts six months; active sleeves rebalance equally each month. Different cohort positions are netted before computing trading/borrow cost scenarios. The ledger warms up before evaluation and requires all six cohorts. For an existing holding with a missing endpoint, `last_observed_close` uses the latest available real adjusted close on or before the date within the recoverable history window. Recorded source dates are reused at the next month boundary. This may span multiple sessions or months and can produce unchanged valuations; it is not an observed endpoint price or a paper rule. The algorithm records `ARL.FilledEndpoints`, including warmup. Signals still require complete real endpoints. Known delistings, unavailable delisting checks, invalid prices and unavailable historical sources stop the study. Stale marks can distort timing, volatility and inference. No settlement-price fallback or claim of fully modeled delisting proceeds is made. Full-universe studies may still stop; a stopped study is not evidence against the strategy.

## Returns and inference

Results are P&L per fixed reference long notional, not funded-account returns. Cumulative values are arithmetic sums of spreads, not CAGR, compounded NAV, margin-adjusted returns or guaranteed feasible trading performance. Account-order simulation is disabled. Financing, taxes, market impact, locate availability and realized historical borrow rates are not modeled.

Five predeclared scenarios are gross, low (5 bps trading/300 bps annual borrow), primary (10/300), high (25/300), and stress (25/500). Trading notional uses target minus price-drifted prior inventory. No final forced liquidation is imposed. These are assumptions, not observed execution costs.

The primary mean-spread inference is an intercept-only regression with Bartlett HAC, lag 6, finite-sample correction and normal-reference 95% interval. At least 60 evaluation months are required. This policy is not a universal validity guarantee. An interval above zero is described as conditional positive mean-spread evidence, not true-alpha certification. A zero-crossing interval is lack of clear evidence, not proof that the strategy never works.

FF3 and FF3+MOM are separate modern attribution extensions. Real monthly factors are automatically fetched from fixed French Data Library archives, validated, converted from percent to decimal, hash-recorded and uploaded as a frozen public factor snapshot. Current provider revisions and CIZ definitions can differ from historical releases. HAC lags 3 and 12 are sensitivity estimates, not a search for the best p-value.

If downloading/parsing/coverage fails, the study explicitly omits factor inference (`NOT_RUN_NO_FACTORS`), uses its disclosed zero-RF cash convention, and never fabricates replacement data. The winner-minus-loser dependent variable is not debited RF a second time. Insufficient or degenerate designs produce unavailable inference.

## Sources checked for integration design

Official references are descriptive, not evidence of this release's live execution:

- OpenAI structured outputs: https://developers.openai.com/api/docs/guides/structured-outputs
- OpenAI Responses API: https://developers.openai.com/api/reference/resources/responses/methods/create
- QC authentication: https://www.quantconnect.com/docs/v2/cloud-platform/api-reference/authentication
- QC compiling: https://www.quantconnect.com/docs/v2/cloud-platform/api-reference/compiling-code/create-compilation-job
- QC backtests: https://www.quantconnect.com/docs/v2/cloud-platform/api-reference/backtest-management/create-backtest
- QC security and IP: https://www.quantconnect.com/docs/v2/cloud-platform/security-and-ip
- QC US equity dataset: https://www.quantconnect.com/docs/v2/writing-algorithms/datasets/algoseek/us-equities
- French Data Library: https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html

Review current licenses and account permissions. Normal strategy aggregate exports do not authorize extraction of underlying market data. Cloud data are not locally frozen; source, factors, configuration and remote identities are preserved, not bit-identical future provider datasets.
