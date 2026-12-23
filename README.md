# Cash-First 12h Momentum Rotation, 2% Gate, 6% Trail

Entry for the make.fun bounty
[Clean Hourly Solana Paper Bot Benchmark (Dec 23)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413).

![make.fun](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413.svg)
![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/Dimah28/makefun-clean-hourly-solana-20261223/rank.svg)
![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/Dimah28/makefun-clean-hourly-solana-20261223/reward.svg)

## Strategy

Cash-first momentum rotation on hourly bars:

- Start with a 3.5% probe split evenly across all seven symbols;
  the rest stays in cash.
- Every 12 bars, rank symbols by 12-bar return and rotate into the
  top four that are up more than 2%, targeting 24.5% of equity
  each (just under the 25% weight cap). If nothing qualifies, sell
  back to cash.
- A 6% trailing stop on each holding's peak close caps sharp
  reversals between rotations.
- Two-step rebalancing (sell one bar, buy the next) because sell
  proceeds cannot fund a same-reply buy; a $25 dust band avoids
  fee churn.

Parameters were selected on rolling 72-hour slices of the kit's
dev window against buy-and-hold: this configuration beat the
baseline on 10 of 11 slices with about +3.7% mean excess and
about 1.5% max drawdown. Fully deterministic — no clock, no
environment, no randomness.

## Run

`main.py` speaks the `agent-fun/bars-replay/v1` protocol via the
vendored SDK in `vendor/makefun_bars.py` (Python 3.13, standard
library only).
